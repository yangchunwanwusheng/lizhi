"""固定版本的社区 CodeSearch SDK graph 探针；仅对内置合成源码运行。"""

import argparse
import asyncio
import json
import multiprocessing
import os
import tempfile
import uuid
from pathlib import Path

SAMPLE = 'def calculate_invoice_total(price, quantity):\n    """Calculate invoice total."""\n    return price * quantity\n'


def verify_citation(value, hit):
    """结构化引用必须与已验证命中完全一致。"""
    if (
        not isinstance(value, dict)
        or value.get("path") != hit.file_path
        or type(value.get("start")) is not int
        or type(value.get("end")) is not int
        or value["start"] != hit.start_line
        or value["end"] != hit.end_line
    ):
        raise ValueError("Invalid citation")


def verify_search(termination, error, hits, calls):
    """拒绝错误、空结果和未调用模型的伪成功。"""
    if error or not hits or calls < 1 or termination not in ("submitted", "max_turns"):
        raise ValueError("Search failed")
    return "success" if termination == "submitted" else "partial"


def verify_forced_failure(exc, error_type, timeout_status):
    """只接受 SDK 工作流超时的结构化异常。"""
    if not isinstance(exc, error_type) or exc.status != timeout_status:
        raise ValueError("Expected SDK workflow timeout") from exc
    return "failed_as_expected"


async def cancel_in_flight(search, started, in_flight, timeout):
    """等待客户端在途后取消，并在有限时间内观察传播。"""
    task = asyncio.create_task(search)
    marker = asyncio.create_task(started.wait())
    try:
        done, _ = await asyncio.wait(
            {task, marker}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED
        )
        if task in done or marker not in done or not in_flight():
            raise ValueError("Search did not reach an in-flight model call")
        task.cancel()
        done, _ = await asyncio.wait({task}, timeout=timeout)
        if task not in done:
            raise TimeoutError(
                "Cancellation did not complete within observation window"
            )
        try:
            task.result()
        except asyncio.CancelledError:
            return "failed_as_expected"
        raise ValueError("Search swallowed cancellation or failed differently")
    finally:
        marker.cancel()
        if not task.done():
            task.cancel()


class BoundedClient:
    """三次决策与一次过滤；使用真实上游客户端并禁用底层重试。"""

    def __init__(self, limit, llm, model):
        self.remaining = limit
        self.calls = 0
        self.started = asyncio.Event()
        self.in_flight = False
        from openjiuwen_search_base.llm import OpenJiuwenLLMClient

        self.client = OpenJiuwenLLMClient(llm)
        self.client._model = model

    async def invoke(self, *args, **kwargs):
        if self.remaining <= 0:
            raise RuntimeError("probe model budget exhausted")
        self.remaining -= 1
        self.calls += 1
        self.in_flight = True
        self.started.set()
        try:
            return await self.client.invoke(*args, **kwargs)
        finally:
            self.in_flight = False


def build_clients(llm, model):
    """按探针预算构造 main/filter 两个有界真实客户端。"""
    return {
        "main_llm": BoundedClient(3, llm, model),
        "filter_llm": BoundedClient(1, llm, model),
    }


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--stage",
        choices=["index", "search", "search-timeout", "search-cancel"],
        default="index",
    )
    parser.add_argument("--port", default="29530")
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    from openjiuwen.core.foundation.llm import (
        Model,
        ModelClientConfig,
        ModelRequestConfig,
    )
    from openjiuwen_codesearch import CodeSearchConfig, CodeSearchRetriever
    from openjiuwen_codesearch.config.index import MilvusConfig
    from openjiuwen_codesearch.config.llm import LLMConfig, LLMSuite

    model = os.environ.get("MODEL", "unused")
    llm = LLMConfig(
        model_name=model,
        api_key=os.environ.get("API_KEY", ""),
        base_url=os.environ.get("BASE_URL", ""),
    )
    cfg = CodeSearchConfig(
        llm=LLMSuite(main=llm, filter=llm),
        milvus=MilvusConfig(host=args.host, port=args.port),
    )
    cfg.agent.engine = "graph"
    cfg.agent.max_turns = 3
    cfg.agent.filter_concurrency = 1
    # 超时负例把限时压到 1 秒：真实模型延迟下必须失败，成功即伪成功。
    cfg.agent.time_limit_seconds = 1 if args.stage == "search-timeout" else 120
    cfg.agent.trace_dir = ""
    clients = {}
    core_model = Model(
        model_client_config=ModelClientConfig(
            client_provider="OpenAI",
            api_key=os.environ.get("API_KEY", ""),
            api_base=os.environ.get("BASE_URL", ""),
            max_retries=0,
            timeout=45,
        ),
        model_config=ModelRequestConfig(model=model),
    )
    if args.stage != "index":
        clients = build_clients(llm, core_model)
    collection = "ppj01_" + uuid.uuid4().hex
    print(json.dumps({"stage": "collection", "name": collection}), flush=True)
    r = CodeSearchRetriever(config=cfg, collection_name=collection, **clients)
    with tempfile.TemporaryDirectory(prefix="ppj01-") as directory:
        Path(directory, "invoice.py").write_text(SAMPLE, encoding="utf-8")
        report = await asyncio.wait_for(
            r.index_repository(directory, revision="synthetic-v1", reset=False),
            timeout=120,
        )
        print(
            json.dumps(
                {"stage": "index", "result": report.model_dump()}, ensure_ascii=False
            ),
            flush=True,
        )
        if report.chunks_inserted < 1:
            raise RuntimeError("Index inserted no chunks")
        if args.stage == "search":
            try:
                result = await asyncio.wait_for(
                    r.search(
                        "Where is the invoice total calculated?",
                        revision="synthetic-v1",
                        top_k=1,
                    ),
                    timeout=150,
                )
            except Exception:
                print(
                    json.dumps(
                        {
                            "stage": "search_calls",
                            "termination": "exception",
                            "main_calls": clients["main_llm"].calls,
                            "filter_calls": clients["filter_llm"].calls,
                        }
                    ),
                    flush=True,
                )
                raise
            print(
                json.dumps(
                    {"stage": "search", "result": result.model_dump(mode="json")},
                    ensure_ascii=False,
                ),
                flush=True,
            )
            termination = result.termination.value
            calls = {
                "main_calls": clients["main_llm"].calls,
                "filter_calls": clients["filter_llm"].calls,
            }
            print(
                json.dumps(
                    {"stage": "search_calls", "termination": termination, **calls}
                ),
                flush=True,
            )
            status = verify_search(
                termination, result.error, result.hits, calls["main_calls"]
            )
            print(json.dumps({"stage": "search_status", "status": status}), flush=True)
            lines = (
                Path(directory, "invoice.py").read_text(encoding="utf-8").splitlines()
            )
            for hit in result.hits:
                source = Path(hit.file_path)
                if not source.is_absolute():
                    source = Path(directory, source)
                if (
                    source.resolve() != Path(directory, "invoice.py").resolve()
                    or hit.start_line < 1
                    or hit.end_line < hit.start_line
                    or hit.end_line > len(lines)
                ):
                    raise RuntimeError("Citation outside synthetic source")
                expected = "\n".join(lines[hit.start_line - 1 : hit.end_line])
                header = (
                    f"File: {hit.file_path} (L{hit.start_line}-L{hit.end_line})\n\n"
                )
                actual = hit.text.removeprefix(header)
                if actual.strip() != expected.strip():
                    raise RuntimeError("Citation does not match source")
            print(
                json.dumps({"stage": "citation_readback", "verified": True}), flush=True
            )
            base = os.environ["BASE_URL"].rstrip("/")
            if not base.endswith("/v1"):
                base += "/v1"
            core = Model(
                model_client_config=ModelClientConfig(
                    client_provider="OpenAI",
                    api_key=os.environ["API_KEY"],
                    api_base=base,
                    max_retries=0,
                    timeout=45,
                ),
                model_config=ModelRequestConfig(model=os.environ["MODEL"]),
            )
            answer = await asyncio.wait_for(
                core.invoke(
                    [
                        {
                            "role": "user",
                            "content": f"Return only JSON with keys answer and citation. citation must be an object with path, start, end. Explain this code and cite {result.hits[0].file_path} lines {result.hits[0].start_line} to {result.hits[0].end_line}:\n{result.hits[0].text}",
                        }
                    ],
                    max_tokens=200,
                    temperature=0,
                ),
                timeout=60,
            )
            content = str(getattr(answer, "content", answer))
            print(
                json.dumps(
                    {"stage": "core_answer", "content": content}, ensure_ascii=False
                ),
                flush=True,
            )
            data = json.loads(
                content.removeprefix("```json").removesuffix("```").strip()
            )
            verify_citation(data.get("citation"), result.hits[0])
            print(
                json.dumps(
                    {"stage": "core_citation", "verified": True, "status": status}
                ),
                flush=True,
            )
        elif args.stage == "search-timeout":
            from openjiuwen.core.common.exception.codes import StatusCode
            from openjiuwen.core.common.exception.errors import ExecutionError

            task = asyncio.create_task(
                r.search(
                    "Where is the invoice total calculated?",
                    revision="synthetic-v1",
                    top_k=1,
                )
            )
            done, _ = await asyncio.wait({task}, timeout=60)
            if task not in done:
                task.cancel()
                raise TimeoutError("SDK timeout was not observed within 60 seconds")
            try:
                task.result()
            except ExecutionError as exc:
                status = verify_forced_failure(
                    exc, ExecutionError, StatusCode.WORKFLOW_EXECUTION_TIMEOUT
                )
                print(
                    json.dumps(
                        {
                            "stage": "search_timeout",
                            "outcome": "sdk_timeout",
                            "code": exc.code,
                            "main_calls": clients["main_llm"].calls,
                        }
                    ),
                    flush=True,
                )
            else:
                raise ValueError("Search returned without SDK workflow timeout")
            print(
                json.dumps({"stage": "search_timeout_status", "status": status}),
                flush=True,
            )
        elif args.stage == "search-cancel":
            main_client = clients["main_llm"]
            status = await cancel_in_flight(
                r.search(
                    "Where is the invoice total calculated?",
                    revision="synthetic-v1",
                    top_k=1,
                ),
                main_client.started,
                lambda: main_client.in_flight,
                60,
            )
            print(
                json.dumps(
                    {
                        "stage": "search_cancel",
                        "outcome": "cancelled",
                        "main_calls": main_client.calls,
                        "status": status,
                    }
                ),
                flush=True,
            )
            # 取消不得破坏索引：同一 collection 用全新客户端与实例重搜必须可用。
            fresh = build_clients(llm, core_model)
            r2 = CodeSearchRetriever(config=cfg, collection_name=collection, **fresh)
            retry = await asyncio.wait_for(
                r2.search(
                    "Where is the invoice total calculated?",
                    revision="synthetic-v1",
                    top_k=1,
                ),
                timeout=150,
            )
            retry_status = verify_search(
                retry.termination.value,
                retry.error,
                retry.hits,
                fresh["main_llm"].calls,
            )
            print(
                json.dumps(
                    {
                        "stage": "search_after_cancel",
                        "termination": retry.termination.value,
                        "hits": len(retry.hits),
                        "main_calls": fresh["main_llm"].calls,
                        "status": retry_status,
                    }
                ),
                flush=True,
            )


def run_bounded(process, timeout):
    """在截止时间后回收探针子进程，保留其非零退出状态。"""
    process.start()
    try:
        process.join(timeout)
    finally:
        if process.is_alive():
            process.terminate()
            process.join(5)
            if process.is_alive():
                process.kill()
                process.join()
    return process.exitcode


def run_probe():
    """在子进程中运行异步探针及其正常清理。"""
    asyncio.run(main())


if __name__ == "__main__":
    # 总期限覆盖索引、模型请求和取消后的重搜；父进程兜住不可取消的线程。
    process = multiprocessing.get_context("spawn").Process(target=run_probe)
    raise SystemExit(run_bounded(process, 600))
