<div align="center">

<img src="frontend/public/lizhi.svg" width="72" alt="">

# 砺知 (Lizhi)

**When you get your own code wrong, it runs the code and lets you find the line yourself.**

An open-source AI interviewer for people applying for AI jobs. It answers your questions and helps when you're stuck. The interviews, the interface and most of the documentation are in Chinese for now. The part that finds what you misread in a piece of code also [runs in English, in a terminal](#try-the-code-part-in-english).

[![Tests](https://github.com/yangchunwanwusheng/lizhi/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/yangchunwanwusheng/lizhi/actions/workflows/tests.yml)
[![License Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

[Run it](#run-it) · [What we measured, and what fell short](#what-we-have-measured) · [How it works](docs/how-it-works.md) · [Docs](docs/README.md) · [中文](README.md)

</div>

More and more code is written by AI. It runs, but when an interviewer asks about it, you can't explain it. Lizhi reads your résumé, your projects and the job you want, then interviews you about your own work. Say "it retries three times on any failed request" and it doesn't judge that from memory. It runs the function in the background, then comes back with the result and a question:

<img src="docs/images/live-check.webp" alt="The candidate says every failed request is retried three times. The interviewer runs the code and comes back: when the connection drops, one request is sent and the error is raised, with no retry. Which step causes that?">

If a question isn't clear, ask back and it clears that up on the spot. If you can't answer, it doesn't hand you the answer. It asks something smaller first, and once you get there it goes deeper (translated):

> **Interviewer**: ...Say one step in the pipeline suddenly hangs. What do you check first?\
> **Candidate**: ...I haven't worked much with automated pipelines like that. If it hangs, maybe I'd look in the logs for an error first? ...Could you give me a hint? Do you usually start from resources, or from the code?\
> **Interviewer**: The logs are the right place. Leave resources and logic aside for now. Just look at the last line it printed and how long ago that was. What do you need to find out first?\
> **Candidate**: ...So should I first find out whether the program is completely dead, or just very slow and still running in the background? ...Is that right?\
> **Interviewer**: That makes sense. Checking the state of the process first keeps you from misjudging it. If the log says it's still running but nothing moves forward, what would you measure to tell whether it's hung?

<sub>Both used a real model, and in both the candidate and project are made up, not a real person. In the animation, taken from a recorded interview, an AI answered for the candidate from points written beforehand, and the interviewer's lines were generated live. Start the app and click “看一场完整的面试” (watch a full interview) to see all of it, no key needed. The exchange is turns 3 to 5 of an [evaluation record](benchmarks/interview_sim/records/after/D4.json), with the candidate played by a model; dots mark cuts.</sub>

## What it does

### 1. Interviews you, and helps along the way

- **You can ask back.** A term you don't know, a question you don't get, what the interviewer is looking for: it answers on the spot. Ask about the company and it answers from the material you gave it, or says it doesn't know.
- **It helps when you're stuck.** First a smaller question, then a clue, then an explanation using your own project, followed by a variation for you to try. Anything you answered after a hint is marked that way in the review and never counts as solved on your own.
- **It follows your pace.** Two clear answers in a row and it goes deeper. Two answers in a row where you have little to say, and it slows down. The interview still ends on time: minutes saved on one topic go to the next. You can also just ask for easier or harder.

**It runs the code you're talking about.** Say "an empty list returns None". If it can tell which code you mean, it passes that function an empty list in the background while the interview carries on. Then it comes back with the result and asks which line makes the code do that. The model's part is to understand the sentence and set up the cases; right or wrong comes from the record of the run. If the run settles nothing, it says so.

- **If you asked "is that right?" and it agreed to run it, you always get an answer.** For statements you didn't ask about, it checks at most four during the interview and brings up at most two. Up to three more are checked afterwards, and all of them are in the review.
- **It can be wrong.** For how often on code it had not seen, see [what we have measured](#what-we-have-measured). The review keeps the cases it ran and the results, so you can check them yourself.
- **Only statements that can be run can be checked.** "This is more elegant" can't.

### 2. You control what the interviewer knows

Résumé, job post, target company, your open-source projects, past interviews, reviews and your preferences are on one page. Past interviews are kept from the interviewer until you switch them on. Paste a public repository link from GitHub, AtomGit, GitCode or Gitee and it reads the code itself.

Every question shows which material it used. If something is wrong, correct it, switch it off or withdraw it. The next question and the review both go by your change. What you withdraw no longer shows up in the review or in anything you export.

### 3. Learns how to interview you

Some people want an example first. Others want longer to think. After an interview, it first counts which ways of asking worked for you, for example whether a clue got you talking again. Then it picks at most three things to change next time, such as "when stuck, start with a clue".

It rehearses each change first: real moments from your interview are asked the old way and the new way, and changes that make things worse are thrown out. Three kinds can't be rehearsed and go straight to a trial: how long to wait, how long each part lasts, and what to talk about less. One that survives is tried in your next interview, on every other question where that's possible. Afterwards you see how you did with each version and choose to keep it or drop it. Things you ask for yourself, like "shorter questions", skip all this and apply from the next interview.

When your answers alone can't settle it, it asks you first. Answering smoothly may mean you want harder questions, or only that these were easy. So it tells you what it saw, and changes nothing unless you agree.

It adjusts wording, hints and timing. It doesn't train a model, and it can't change how answers are judged, or the facts.

## Practice without an interview

Three exercises you can open on their own:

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

You can try the app without an API key. The demo video is in the contest submission package at `demo/demo_video.mp4`. It is not included in the repository.

**With Docker** (Compose 2.17 or newer), allow about 4 to 10 minutes for the first build, depending on your connection and cache.

```bash
git clone https://github.com/yangchunwanwusheng/lizhi.git
cd lizhi
docker compose up -d --wait
```

Open http://127.0.0.1:5175/. It also uses ports 8000, 8091 and 5433. Stop it with `docker compose down`; your data stays. If downloads are slow in China, [switch to a local mirror](docs/deployment.md#下载慢或者连不上) (Chinese).

If the build reports `Cannot connect to proxy`, Docker may have passed your host's proxy settings into the build. If you can reach the download servers directly, clear those settings for this build only and then start the app.

```bash
docker compose build --build-arg HTTP_PROXY= --build-arg HTTPS_PROXY= --build-arg http_proxy= --build-arg https_proxy=
docker compose up -d --wait
```

**Without Docker**, install [uv](https://docs.astral.sh/uv/) (it downloads Python for you) and Node.js 22, clone and enter the directory as above, then run this. It starts the workflow service too:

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

**Where to click first:** “看一场完整的面试” (watch a full interview) plays back a recorded one, from the opening to the review and the next interview, with notes on why the interviewer did what it did. Under the claim that turned out wrong, “不信？自己再跑一遍” (don't believe it? run it yourself) runs that same code on your machine. To try it yourself, “用示例项目体验” (try the sample project) opens the interview plan, where “开始面试” starts it, and “60秒猜一段代码” (guess some code in 60 seconds) is the first exercise above. None of them needs an account or an upload.

||Without a key|With a model key|
|---|---|---|
|Interview|Watch a recorded one in full; your own follows a prepared outline, with coding tasks and a review|Follows up, answers, helps, adjusts the pace, voice available|
|Afterwards|Review|Also suggests a new way to question you|
|Predict the code|Fully usable, including your own code|Questions are reworded to sound more conversational|
|Test your claim|The interviewer makes statements about the code; you spot the false ones|Make your own statement and have it checked|
|Check your pitch|A recorded example, labelled as such|Present your own project and hear it retold|

For the right-hand column, copy `.env.example` to `.env`, fill in these three, and run the last command above again (the same file works for Docker):

```text
BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
API_KEY=your key
MODEL=qwen3.8-flash
```

This is what we use, from Alibaba Cloud. For another service with an OpenAI-compatible API, changing these three is enough, but we haven't tried them one by one. There is no spending limit on interviews, so set one with your provider. More in [quick start](docs/quickstart.md#接上模型) (Chinese).

## What we have measured

|Question|Result|How|
|---|---|---|
|Does it answer a question immediately?|Baseline 9/40. The four runs scored 28/34, 35/43, 40/41, 34/37 against a 90% target.|Six simulated candidates per run. We also used them during development. Three other candidates were evaluated separately on [30 December](docs/evaluation-1230.md). [All runs](benchmarks/interview_sim/README.md)|
|When you get stuck, does it help?|The baseline recovered in 6/22 cases within two turns. The four runs scored 8/19, 6/13, 8/16, 4/14. The target was 60%.|Pace matched the expected level by answer four in 4/6, 4/6, 2/6, 4/6 interviews. The target was at least 5/6.|
|How fast does it reply?|Median latency was 2,831 ms at baseline and 2843, 2777, 2808, 3027 ms across the four runs.|Text only. The four medians cover 172, 171, 181, 173 model-assisted turns respectively. We excluded rule-only replies.|
|Does the next interview suit you better?|The first study found no improvement. In the [30 December study](docs/evaluation-1230.md), simulated candidates with scripted feedback gained 11.88 percentage points over no learning. This does not establish autonomous learning. The sole confirmation request was declined.|Rehearsing changes and using them directly scored 3.2 and 0.1 percentage points below the no-learning baseline on average. [Three-way comparison](benchmarks/interview_sim/README.md#学了以后第二场有没有更合他)|
|Can a live code check be wrong?|Of 40 checkable statements in a set of 60, the first pass gave 18 verdicts and the second gave 23. Clear reversals numbered 0 and 1. On the second pass one false statement was accepted, and 17 statements got no verdict.|We saw aggregate results before reusing the set. We scored the other 20 statements separately. [Results and limitations](benchmarks/live_check/README.md) (Chinese)|
|Does the interviewer get the right material?|Right in 39 of 40 new cases, with corrected or withdrawn material mixed in 0 times. Before the change it was 13, with 49. Sending everything gets 40, with 620|Offline, two made-up candidates. The cases were written by a separate agent that had not seen the method. [Recompute it without a key](backend/tests/evals/casefile/run.py)|
|Does it save anything with a lot of material?|One case fewer, for an eighth of the tokens per question when there is a lot of material: about 4,000 against about 32,000|Same test, tokens estimated from text length|
|Are the questions better for it?|No visible difference|Real model, 23 moments, judged by a model|
|Does it get code wrong?|Yes. In the last two of seven batches, 22 of 100 sampled functions (22%) had at least one wrong statement. These runs predate the latest engine changes|Each batch is 8 to 10 new repositories, run once. The target was 0, and none of the seven met it. From the fourth batch on, AI judges with no part in building the engine read the source, and they are stricter: 25 of 88, 36 of 101, then 11 of 50 twice. Most errors are a missing condition or a situation that cannot happen in real life, not a wrong result. A version revised after the sixth batch did no better on the seventh, so it was not adopted. [Every one is listed](benchmarks/unseen_repos/README.md) (Chinese)|
|What did the two trials cost?|¥0.48 and ¥0.78. The latter included ¥0.37 for review and learning.|AI answered on the page using synthetic profiles. The 30-turn trial spanned a version change and had one additional failed turn. [Trial details](docs/evaluation-notes.md) (Chinese)|

There is no data on real learners yet. The conversations and every judgment behind the first four rows are in the repository, and [they can be recomputed without a key](benchmarks/interview_sim/README.md) (Chinese). Method and failures: [evaluation](docs/evaluation.md) (Chinese).

## Where openJiuwen is used

Every interview turn, checking what you say about code, and learning from past interviews all run on [openJiuwen](https://github.com/openJiuwen-ai/agent-core), an open-source agent framework. The code is in `services/jiuwen/`; see [architecture](docs/architecture.md) (Chinese).

<details>
<summary>openJiuwen components used, and what each one is for</summary>

|Component|Used for|If removed from this project|
|---|---|---|
|`Workflow`|Every interview turn; three listeners retelling at once|No follow-ups, only a fixed outline, and no retelling|
|`ReActAgent`|Decides which cases to run when checking a statement; suggests changes after an interview|Statements can't be checked on the spot, nothing is learned|
|`AgentRail`|Limits attempts, resumes after a network error|The agent could keep trying forever, or start over after one dropped connection|
|`ContextEngine`|Last check before material reaches the model: keeps it within the limit, blocks what you withdrew|One check fewer. With only this step removed and the backend still selecting material, each question uses about 20,000 tokens instead of 4,000 when there is a lot of material|
|Multi-agent team runtime|Gives proposing, testing and judging a change to separate roles, each seeing only its part|Revealing both the new wording and the requested change shifted the votes toward the new wording. [Measured on 60 pairs](benchmarks/blind_judge/README.md): new and old win 17 each when it isn't told, 42 to 7 when it is|
|`agent_evolving` Trainer|Runs those steps in a loop and drops changes that make things worse|Bad changes would be tried on you too|

Which file does what: [use of openJiuwen and contributions](docs/contest/ecosystem/ecosystem_report.md) (Chinese).

</details>

**Giving back.** We fixed framework problems we found along the way and sent them upstream. As of 31 December 2026, the four team members had submitted 44 distinct pull requests across agent-core, SkillHub and agent-plugin. Of these, 19 were merged, 21 were open and 4 were closed without merging. We also verified 20 issues opened by the team ([list](docs/contest/ecosystem/ecosystem_report.md#22-issue和pr), Chinese). Two small add-ons for other agents (Skills) are published: [one](https://agentichub.openjiuwen.com/skills/41d35f206ceb4ac382aeceddb9c2c51f) checks an earlier judgement against a test result, [the other](https://agentichub.openjiuwen.com/skills/f60bc99fe859422ebd8d5fe0aa67704b) finds an input that tells two explanations apart.

To use it inside WorkSwarm, install [integrations/workswarm](integrations/workswarm/README.md) (Chinese), a small interview team: interviewer, checker and reviewer, each seeing only its own material.

To check yourself before a merge, there is [integrations/guess-before-merge](integrations/guess-before-merge/README.md) (Chinese), a Skill for coding agents: after the agent writes a function, you predict what it does in a few cases, the function is run, and you see the line you had wrong.

### Try the code part in English

The part that judges code is a separate package, [mindiff](packages/mindiff/README.md), and uses only the Python standard library. It needs no key. After cloning, with [uv](https://docs.astral.sh/uv/) installed, this asks you a few questions about a function and shows where your picture of it differs:

```shell
uvx --from ./packages/mindiff mindiff --lang en packages/mindiff/src/mindiff/corpus/call_with_retry.py::call_with_retry
```

## Before you use it

- It reads and runs Python only. For projects in other languages it can still interview you from your résumé and what you tell it, but can't check the code.
- Code you paste runs on your own machine. By default it runs in a restricted child process with limits on syntax, steps and time. That is not an isolation boundary and won't stop someone determined to get around it. Don't paste code you don't trust; if several people will use it, switch to single-use containers.
- With a model configured, parts of your material and your answers are sent to that model service, and you pay for the usage.
- The defaults are for one person on one machine. Before letting others use it, read [deployment](docs/deployment.md) and **change the default passwords for the database and the internal service**.

All of them: [known limitations](docs/limitations.md).

## Contributing

What helps most: tell us when it judged you wrongly, add a common misconception it doesn't know, or send a function it can't make questions for. New here? Start with [these small tasks](CONTRIBUTING.md#第一次来从哪里下手) (Chinese), or see the [roadmap](docs/roadmap.md) (Chinese). See [CONTRIBUTING.md](CONTRIBUTING.md); people who have helped so far are in [CONTRIBUTORS.md](CONTRIBUTORS.md). Issues in English are welcome. Please report security problems privately, see [SECURITY.md](SECURITY.md).

## License and sources

[Apache-2.0](LICENSE), except four learning cards adapted from OWASP, which are [CC BY-SA 4.0](corpus/agent-app-dev/SOURCES.md#按cc-by-sa-40发布的四张卡). Third-party code in the repository is under 1%, listed in the [third-party statement](docs/third_party.md) and [NOTICE](NOTICE). The public commit history starts at 2.0; see [project history](docs/history.md) for what was left out and why.
