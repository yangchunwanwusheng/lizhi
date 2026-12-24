<div align="center">

<img src="frontend/public/lizhi.svg" width="72" alt="">

# ProofPilot (Lizhi)

**You wrote this code. Do you actually understand it?**

Guess first. Then it really runs. You see the exact line you had wrong, and tomorrow you prove it on a different function.

[Run it in three minutes](#run-it-in-three-minutes) · [How it decides](docs/how-it-works.md) · [Docs](docs/README.md) · [中文](README.md)

</div>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/mind-dark.png">
  <img src="docs/images/mind-light.png" alt="Result page of the code-in-your-head exercise: the except Exception you imagined on the left, the real except TimeoutError on the right">
</picture>

More and more code is written by AI. It runs, but when someone asks about it you can't explain it. ProofPilot is an interview practice tool that asks you about your own project. It tests the person, not the code: it doesn't care how good the code is, only whether what you believe matches what the code does.

Mock interview tools often let a model score your answers. Here, **what the code does is settled by running it**, whatever a model says. Only things that can't be run are left to a model, such as what your sentence means or whether people understood you, and you are shown what it based that on.

You can paste a function, upload a `.py` file, or add a résumé, project documents and links to public repositories. Databases, payment services and other external calls are replaced with stand-ins, so there is no environment to set up.

The interface and most of the documentation are in Chinese.

## Three exercises

### The code in your head

Guess the answer to a few "what happens if" questions. From your choices it works back to the version of the code you had in mind, puts it next to the real one, and marks the line that differs. In the picture above, the person believed every failure is retried. Only timeouts are. A dropped connection raises straight away.

No model is involved. It picks the best match from a catalogue of common misconceptions. If your idea isn't in there, it says it can't tell, or points to a nearby line.

### Face the code

Say in one sentence what your code does, and the program runs on the spot. If you are wrong, you get the run that proves it. It also works the other way round: the interviewer makes statements, some of them false, and you see whether you nod along.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/duel-dark.png">
  <img src="docs/images/duel-light.png" alt="Face the code: the interviewer claims a failed payment is always recorded, a real run shows it is not, and line 12 is highlighted">
</picture>

> **Not live yet, being merged**: when you say something wrong, it reconstructs the code you had in mind and shows it next to the real code. Once you confirm, it goes on your list, and you will be asked again on different code.

### After you leave

You present your project and walk out. How do the people in the room retell it? Three AI listeners who have not seen your résumé each retell what they heard, and the decision maker only reads the retellings. For each thing you wanted them to remember, you see where it got lost.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/echo-dark.png">
  <img src="docs/images/echo-light.png" alt="After you leave: of three things you wanted remembered, one got through">
</picture>

### Prove it the next day

Every mismatch from the three exercises can go on one list. Redoing it the same day doesn't count. From the next day on, a code mistake is tested again on a different function, and something you failed to get across is told again to new listeners. Pass twice more over the following days and it comes off the list.

Besides the exercises there is also a full technical interview that asks follow-up questions based on your material, lets you write code midway, and reviews every answer afterwards.

## Run it in three minutes

You need [uv](https://docs.astral.sh/uv/) and Node.js 22. No API key and no Docker. The first run downloads dependencies, so it depends on your connection.

Windows:

```powershell
git clone https://atomgit.com/yangchunwanwu/proofpilot-jiuwen.git
cd proofpilot-jiuwen
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1
```

Linux and macOS:

```bash
git clone https://atomgit.com/yangchunwanwu/proofpilot-jiuwen.git
cd proofpilot-jiuwen
uv --directory backend sync --locked --python 3.13
uv --directory services/jiuwen sync --locked --python 3.12
npm --prefix frontend ci
npm --prefix frontend run build
backend/.venv/bin/python scripts/studio.py
```

Open http://127.0.0.1:18962/ and click “60秒猜一段代码”.

||Without a key|With a model key|
|---|---|---|
|The code in your head|Fully usable, including your own code|Questions read more naturally|
|Face the code|Judge the interviewer's statements|Make your own statement and have it checked|
|After you leave|A recorded example, labelled as such|Present your own project and hear it retold|
|Interview|Follows a prepared outline, with coding tasks and review|Follows up on your answers, reviews each one, voice available|

**Just want to try it in a terminal?** One command after cloning, nothing else to install:

```shell
uvx --from ./packages/mindiff mindiff --lang en packages/mindiff/src/mindiff/corpus/call_with_retry.py::call_with_retry
```

The engine behind it is [mindiff](packages/mindiff/README.md). It uses only the Python standard library and works on its own.

## Where openJiuwen is used

openJiuwen is an open-source agent framework that orchestrates workflows, runs agents and calls tools. The interview, the checking, the retelling and the review run on [openJiuwen](https://github.com/openJiuwen-ai/agent-core) `0.1.19.post3`, in `services/jiuwen/`. Résumé clean-up and the coding assistant are simpler and call the model directly from the backend.

|Component|What it does here|Code|Without it|
|---|---|---|---|
|`Runner`|One per process. Runs every workflow and agent and releases sessions|`WorkflowRuntime` in [runtime.py](services/jiuwen/workflows/runtime.py)|Everything below stops, leaving the "without a key" column|
|`Workflow`, `LLMComponent`, `ToolComponent`|Each interview turn: check the request, read material, generate, check citations|`build_workflow` in [graphs.py](services/jiuwen/workflows/graphs.py)|The interview falls back to a fixed outline|
|Parallel `Workflow` branches and streaming|Three listeners hear and retell at the same time, each shown as it finishes|`graph` in [echo.py](services/jiuwen/agents/echo.py)|Only the recorded example is available|
|`ReActAgent` with `LocalFunction` tools|The checker chooses which cases to run against your statement and whether to continue after seeing results|`Checker` in [duel.py](services/jiuwen/agents/duel.py)|You can't make your own statements|
|`AgentRail`|Limits the checker's attempts, stops it once it has a view, resumes after network errors and rate limits|`Budget` and `__aenter__` in [duel.py](services/jiuwen/agents/duel.py)|The checker may keep trying, and one dropped connection restarts it|
|`ReActAgent` reading on demand|Picks one more piece of code to read before a follow-up. Off by default, enabled by you per interview|`_select_evidence` in [retrieval.py](services/jiuwen/agents/retrieval.py)|Follow-ups only use material chosen in advance|
|`WorkflowComponent`|When a new run comes in, rechecks whether the earlier judgement should be withdrawn|`ReceiptReview` in [receipt_review.py](services/jiuwen/workflows/receipt_review.py)|A real run cannot overturn the interviewer's earlier view|
|`LLMCallEvents` callbacks|Records the tokens each request used|`lifespan` in [server.py](services/jiuwen/server.py)|No record of cost|

### Two Skills

Two parts work on their own and are listed on the openJiuwen Agentic Hub:

- [Execution receipt review](https://agentichub.openjiuwen.com/skills/41d35f206ceb4ac382aeceddb9c2c51f) `1.0.0`: checks an earlier judgement against a test result and says whether to withdraw it, keep it, or that the evidence is not enough. [Source and usage](services/jiuwen/receipt-review/README.md)
- [Rule contrast](https://agentichub.openjiuwen.com/skills/f60bc99fe859422ebd8d5fe0aa67704b) `1.0.0`: when two explanations both fit, finds an input that tells them apart. [Source and usage](services/jiuwen/rule-contrast/README.md)

### Changes sent upstream

Problems we ran into and fixed in [openJiuwen/agent-core](https://atomgit.com/openJiuwen/agent-core). Status as of 24 December 2026:

|Change|Status|
|---|---|
|[#4723](https://atomgit.com/openJiuwen/agent-core/merge_requests/4723) The trainer can require a check and keep only versions that pass|Merged|
|[#4471](https://atomgit.com/openJiuwen/agent-core/merge_requests/4471) `false` and `0` in REST forms are no longer dropped|Open|
|[#4717](https://atomgit.com/openJiuwen/agent-core/merge_requests/4717) A workflow timeout names the workflow|Open|
|[#4634](https://atomgit.com/openJiuwen/agent-core/merge_requests/4634) When a node fails, the rest of the batch is collected before raising|Open|
|[#4718](https://atomgit.com/openJiuwen/agent-core/merge_requests/4718) Stopping code execution also ends the child processes it started|Open|

The version this project pins does not include them yet.

## How accurate is it

We count both kinds of error: people who understood but were told they were wrong, and people who were wrong but not caught.

> Numbers to be added. See [how it is evaluated](docs/evaluation.md). There is no data on real learners yet.

## Before you use it

- Python code only.
- Code you paste runs on your own machine. Syntax, steps and time are limited, but that won't stop someone determined to get around it. Don't paste code you don't trust.
- The defaults are for one person on one machine. Before letting others use it, read [deployment](docs/deployment.md) and **change the default passwords**.
- With a model configured, parts of your material and your answers are sent to that model service.

All of them: [known limitations](docs/limitations.md).

## Contributing

What helps most: tell us when it judged you wrongly, write a new misconception rule, or send a function it can't handle. See [CONTRIBUTING.md](CONTRIBUTING.md). Issues in English are welcome. Please report security problems privately, see [SECURITY.md](SECURITY.md).

## License

[Apache-2.0](LICENSE). The early prototype was built on [Yuxi](https://github.com/xerrors/Yuxi) (MIT). What remains of it and other third-party sources are listed in [NOTICE](NOTICE).
