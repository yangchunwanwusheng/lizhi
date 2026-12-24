<div align="center">

<img src="frontend/public/lizhi.svg" width="72" alt="">

# ProofPilot (Lizhi)

**An AI interviewer that answers your questions and helps when you're stuck. After each interview it uses your feedback to change how it questions you next time.**

Open-source interview practice for people applying for AI jobs. The interviews, the interface and most of the documentation are in Chinese for now. The part that finds what you misread in a piece of code also [runs in English, in a terminal](#try-the-code-part-in-english).

[Run it](#run-it) · [How it works](docs/how-it-works.md) · [Docs](docs/README.md) · [中文](README.md)

</div>

More and more code is written by AI. It runs, but when an interviewer asks about it, you can't explain it. ProofPilot reads your résumé, your projects and the job you want, then interviews you about your own work.

Most mock interviews ask and score. Get stuck, and they move on. This one helps you find the answer first (translated):

> **Interviewer**: What happens if the reconciliation job runs twice?
> **You**: Uh, nothing, I think?
> **Interviewer**: Let's make it smaller. When the same payment arrives a second time, is it already in the database?
> **You**: Yes... oh, so it gets added again.
> **Interviewer**: Right. How would you make it count only once?

<sub>An illustration, not a recorded conversation.</sub>

## What it does

### 1. Interviews you, and helps along the way

- **You can ask back.** A term you don't know, a question you don't get, what the interviewer is looking for: it answers on the spot. Ask about the company and it answers from the material you gave it, or says it doesn't know.
- **It helps when you're stuck.** First a smaller question, then a clue, then an explanation using your own project, followed by a variation for you to try. Anything you answered after a hint is marked that way in the review and never counts as solved on your own.
- **It follows your pace.** Two clear answers in a row and it goes deeper. Two answers in a row where you have little to say, and it slows down. The interview still ends on time: minutes saved on one topic go to the next. You can also just ask for easier or harder.

### 2. You control what the interviewer knows

Résumé, job post, target company, your open-source projects, past interviews, reviews and your preferences are on one page. Paste a public repository link from GitHub, AtomGit, GitCode or Gitee and it reads the code itself.

Every question shows which material it used. If something is wrong, correct it, switch it off or withdraw it, and that applies from the next question.

### 3. Learns how to interview you

Some people want an example first. Others want longer to think. After an interview, it looks through your own words and feedback for at most three things to change next time, such as "when stuck, start with an example from your project".

Changes it comes up with are compared before you see them. It takes real moments from your past interviews, writes the question the old way and the new way, and asks a second AI, which doesn't know which is new, to pick the one that suits you better. Only changes that win are used next time. Things you ask for yourself, like "shorter questions", skip the comparison and apply from the next interview. You see what changed and why, and can switch off any of it.

It adjusts wording, hints and timing. It doesn't train a model, and it can't change how answers are judged, or the facts.

## The interviewer's tools

If you say "an empty list returns None" in the interview, it takes the function you are discussing, passes it an empty list in the background, and tells you the result a little later. This only works for statements that can be run. "This is more elegant" can't be checked.

There are also three separate exercises you can do without an interview:

|Exercise|What you do|
|---|---|
|**Predict the code** (脑内代码)|Read a function and guess what happens in a few cases. From your guesses it picks the closest of a set of common misconceptions, shows the code you seem to have imagined next to the real code, and marks the line that differs|
|**Test your claim** (当场对质)|Say in one sentence what your code does, and it runs on the spot. If you're wrong, it shows you an input that proves it|
|**Check your pitch** (你走之后)|Three AI listeners who haven't seen your résumé retell your introduction. For each point you wanted them to remember, you see whether you never said it clearly, they misunderstood it, or it changed in the retelling|

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/mind-dark.png">
  <img src="docs/images/mind-light.png" alt="Result page: the except Exception you imagined on the left, the real except TimeoutError on the right, line 8 marked as different">
</picture>

The person in the picture believed every failure is retried. Only timeouts are. A dropped connection raises straight away.

Mistakes go on a list. From the next day on you are tested on the same misconception in different code, and it takes three passes to cross one off.

## Run it

It starts without an API key, so you can look around first. Answering, helping and learning need a model. The first run downloads dependencies and builds the page, so allow several minutes.

**With Docker** (Compose v2):

```bash
git clone https://github.com/yangchunwanwusheng/lizhi.git
cd lizhi
docker compose up -d --wait
```

Open http://127.0.0.1:5175/. It also uses ports 8000, 8091 and 5433. Stop it with `docker compose down`; your data stays.

**Without Docker**, install [uv](https://docs.astral.sh/uv/) and Node.js 22, clone and enter the directory as above, then run:

```powershell
# Windows
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1
```

```bash
# Linux and macOS
uv --directory backend sync --locked --python 3.13
uv --directory services/jiuwen sync --locked --python 3.12
npm --prefix frontend ci
npm --prefix frontend run build
backend/.venv/bin/python scripts/studio.py
```

Open http://127.0.0.1:18962/. Press Ctrl+C to stop.

**Where to click first:** the button “用示例项目体验” (try the sample project) starts an interview. “60秒猜一段代码” (guess some code in 60 seconds) is the first exercise above. Neither needs an account or an upload.

||Without a key|With a model key|
|---|---|---|
|Interview|Follows a prepared outline, with coding tasks and a review|Follows up, answers, helps, adjusts the pace, voice available|
|Afterwards|Review|Also learns how to interview you|
|Predict the code|Fully usable, including your own code|Questions are reworded to sound more conversational|
|Test your claim|The interviewer makes statements about the code; you spot the false ones|Make your own statement and have it checked|
|Check your pitch|A recorded example, labelled as such|Present your own project and hear it retold|

For the right-hand column, copy `.env.example` to `.env`, fill in these three, and run the last command above again (the same file works for Docker):

```text
BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
API_KEY=your key
MODEL=qwen3.8-flash
```

This is what we use, from Alibaba Cloud. Other services with an OpenAI-compatible API should work, but we haven't tried them one by one. The project sets no spending limit, so set one with your provider. More in [quick start](docs/quickstart.md#接上模型) (Chinese).

## How well does it work

|Question|Result|Data|
|---|---|---|
|Questions about terms or wording answered on the spot|To be added|Simulated candidates|
|Stuck candidates who give a real answer within two rounds of help|To be added|Simulated candidates|
|Learned changes that match what the person really prefers|To be added|Simulated candidates|
|A true statement about code, judged false|To be added|Generated cases, settled by running the code|
|A false statement about code, not caught|To be added|Generated cases, settled by running the code|

Simulated candidates are played by a model, not real people. There is no data on real learners yet. Method and failures: [evaluation](docs/evaluation.md).

## Where openJiuwen is used

Every interview turn, checking what you say about code, and learning from past interviews all run on [openJiuwen](https://github.com/openJiuwen-ai/agent-core), an open-source agent framework. The code is in `services/jiuwen/`; see [architecture](docs/architecture.md) (Chinese).

<details>
<summary>openJiuwen components used, and what each one is for</summary>

|Component|Used for|If removed from this project|
|---|---|---|
|`Workflow`|Every interview turn; three listeners retelling at once|No follow-ups, only a fixed outline, and no retelling|
|`ReActAgent`|Decides which cases to run when checking a statement; suggests changes after an interview|Statements can't be checked on the spot, nothing is learned|
|`AgentRail`|Limits attempts, resumes after a network error|The agent could keep trying forever, or start over after one dropped connection|
|`ContextEngine`|Last check before material reaches the model: shortens what is too long, blocks what you withdrew|Long material would simply be cut off|
|Multi-agent team runtime|Gives proposing, testing and judging a change to separate roles, each seeing only its part|The one choosing would know which wording is new|
|`agent_evolving` Trainer|Runs those three steps in a loop and keeps only changes that win|Changes would be used without being compared|

Which file does what: [use of openJiuwen and contributions](docs/contest/ecosystem/ecosystem_report.md) (Chinese).

</details>

**Giving back.** We fixed framework problems we found along the way and sent them upstream. [#4723](https://atomgit.com/openJiuwen/agent-core/merge_requests/4723) is merged and four more are waiting for review. Two small add-ons for other agents (Skills) are published: [one](https://agentichub.openjiuwen.com/skills/41d35f206ceb4ac382aeceddb9c2c51f) checks an earlier judgement against a test result, [the other](https://agentichub.openjiuwen.com/skills/f60bc99fe859422ebd8d5fe0aa67704b) finds an input that tells two explanations apart.

### Try the code part in English

The part that judges code is a separate package, [mindiff](packages/mindiff/README.md), and uses only the Python standard library. It needs no key. After cloning, with [uv](https://docs.astral.sh/uv/) installed, this asks you a few questions about a function and shows where your picture of it differs:

```shell
uvx --from ./packages/mindiff mindiff --lang en packages/mindiff/src/mindiff/corpus/call_with_retry.py::call_with_retry
```

## Before you use it

- It reads and runs Python only. For projects in other languages it can still interview you from your résumé and what you tell it, but can't check the code.
- Code you paste runs on your own machine. Syntax, steps and time are limited, but that won't stop someone determined to get around it. Don't paste code you don't trust.
- With a model configured, parts of your material and your answers are sent to that model service, and you pay for the usage.
- The defaults are for one person on one machine. Before letting others use it, read [deployment](docs/deployment.md) and **change the default passwords for the database and the internal service**.

All of them: [known limitations](docs/limitations.md).

## Contributing

What helps most: tell us when it judged you wrongly, add a common misconception it doesn't know, or send a function it can't make questions for. See [CONTRIBUTING.md](CONTRIBUTING.md); people who have helped so far are in [CONTRIBUTORS.md](CONTRIBUTORS.md). Issues in English are welcome. Please report security problems privately, see [SECURITY.md](SECURITY.md).

## License and sources

[Apache-2.0](LICENSE), except four learning cards adapted from OWASP, which are [CC BY-SA 4.0](corpus/agent-app-dev/SOURCES.md#按cc-by-sa-40发布的四张卡). Third-party code in the repository is under 1%, listed in the [third-party statement](docs/third_party.md) and [NOTICE](NOTICE). The public commit history starts at 2.0; see [project history](docs/history.md) for what was left out and why.
