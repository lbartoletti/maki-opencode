# maki-opencode

A [maki](https://maki.sh) package that gives maki access to the models of
[OpenCode](https://opencode.ai), its free ones included, by running the
OpenCode command-line program. It adds two things to maki:

- the **`opencode` tool**: the model you chat with in maki hands one task to
  OpenCode and gets its answer back, for a second opinion or a review;
- the **`opencode-cli` provider**: pick `opencode-cli/<model>` with `/model`,
  and every turn of the chat is answered by OpenCode.

OpenCode's gateway serves its free models (`opencode/*-free`, `big-pickle`)
only to the OpenCode program. Any other client gets a refusal, maki's
built-in `opencode` provider included:

```
{"type":"error","error":{"type":"FreeUsageLimitError","message":"Free usage limit reached. Free models work in OpenCode (https://opencode.ai); ..."}}
```

So the package never calls the model API. It starts `opencode run`, and
OpenCode answers with its own agent and its own tools.

## Requirements

| Component | Version | Notes |
| --- | --- | --- |
| maki | 0.7.0 or newer | tested with 0.7.4 |
| OpenCode | 2.x | tested with 2.5.1. Version 1 uses other permission names (see OpenCode's permission guide), so the `review` agent would not apply; not tested. |
| Python | 3.9 or newer, as `python3` on `PATH` | runs the provider's local proxy; the tests pass with 3.9.6 and 3.15.3 |
| System | macOS or Linux | tested on macOS 27.2.1 (arm64) only. Windows is not supported: the proxy uses POSIX process groups. |

## Accounts

- **OpenCode, free models: no account.** `opencode auth list` printed
  `No authenticated integrations` on the machine where this package was
  tested, and the free models answered. Muse Ember 1.1 Free is offered only
  in some regions.
- **OpenCode, paid models: optional.** Sign in to the
  [OpenCode Console](https://opencode.ai/console), add credits or subscribe
  to OpenCode Go, then connect the CLI with `opencode auth login`. Those
  models are then named like the others, `provider/model`; this package was
  not tested with them.
- **maki.** The `opencode` tool is called by the model you chat with, so maki
  needs that model's provider set up as usual (`maki auth login`). The
  `opencode-cli` provider itself needs no key.

## Installation

### 1. Install OpenCode

Pick one method (from [OpenCode's documentation](https://opencode.ai/docs/)):

```sh
brew install opencode                          # Homebrew core, used for the tests
brew install anomalyco/tap/opencode-v2         # OpenCode's own tap
curl -fsSL https://opencode.ai/v2/install | bash
npm install -g @opencode/cli
```

Check that it runs and reaches a free model:

```sh
opencode --version
opencode models
opencode run --standalone -m opencode/deepseek-v4.1-flash-free "Reply with exactly: OK"
```

`opencode models` lists the model ids, for example
`opencode/deepseek-v4.1-flash-free` and `opencode/muse-ember-1.1-free`. The
last command ends with the line `OK`. If it prints `Free usage limit reached`, see
[Usage limit](#usage-limit).

### 2. Add the package to maki

Declare the package in `~/.config/maki/init.lua`:

```lua
maki.pack.add({
  { src = "https://github.com/lbartoletti/maki-opencode", version = "main" },
})
```

maki installs it when it starts and asks you to confirm the source. A local
clone works the same way, with its path as `src`.

To use the provider, allow its models in the `maki.setup` call of the same
file. Without this line maki refuses them with
`model "opencode-cli/..." is not allowed by provider model policy`:

```lua
maki.setup({
  provider = {
    allowed_models = { "opencode-cli/*" },  -- next to your other entries
  },
})
```

Run `/reload` or restart maki. maki asks once to approve what the package
requests:

- `run`, to start `opencode` and the proxy;
- `net`, limited to `127.0.0.1`, to reach the proxy;
- `fs_read`, to find the package directory, maki's state directory, the
  working directory and `~/.config/maki/AGENTS.md`.

Until you approve, maki prints
`warning: maki-opencode: permission approval is required for run` and the
package does not load.

### 3. Update

`/packupdate maki-opencode` shows the old and new commits and asks again for
any permission the new version adds.

## Using the `opencode` tool

Ask the model in maki to call it, for example "ask opencode with muse-ember
to review the diff in /tmp/rev-1234". The tool takes:

| Parameter | Default | Meaning |
| --- | --- | --- |
| `prompt` | required | The task. OpenCode does not see the maki conversation, so the prompt must stand on its own. |
| `model` | `opencode/deepseek-v4.1-flash-free` | Any `provider/model` that `opencode models` lists. |
| `agent` | `review` | `review`, `plan` or `build`, see [Agents](#agents). |
| `cwd` | maki's working directory | Directory OpenCode works in. |
| `session` | a new session | The `ses_...` id an earlier call returned, to continue that conversation. |
| `timeout_secs` | 900 | OpenCode is stopped after this many seconds, and the result says so. |
| `instructions` | `true` | Prepend `~/.config/maki/AGENTS.md` to a new session. |

A call for a read-only review of a frozen directory:

```json
{
  "prompt": "Review change.diff against the files next to it. List defects with file:line, most severe first.",
  "model": "opencode/muse-ember-1.1-free",
  "agent": "review",
  "cwd": "/tmp/rev-1234",
  "timeout_secs": 600
}
```

The result is OpenCode's answer, then a summary. From a run on a one-line C
file, answer shortened:

```
**`div.c` review:**
- `b == 0`: division by zero is undefined behaviour and typically traps.
...

---
model: opencode/muse-ember-1.1-free  agent: review
session: ses_d7f01e8d3ffeVM6IEUIun16Mqv (pass it as `session` to continue)
tokens: in 4391, out 368; exit: 0
opencode tool calls:
  - read /private/tmp/rev-demo [completed]
  - read /private/tmp/rev-demo/div.c [completed]
  - glob /private/tmp/rev-demo [completed]
```

An unknown model, a refusal or a timeout comes back as a tool error, with
OpenCode's message on an `error:` line.

### Agents

| Agent | Reads files | Edits files | Shell | Network |
| --- | --- | --- | --- | --- |
| `review` (this package) | yes, except `*.env` | no | no | no |
| `plan` (OpenCode's) | yes | no | yes | yes |
| `build` (OpenCode's) | yes | yes | yes | yes |

`review` is defined in `opencode/agents/review.md`, which the package loads
through `OPENCODE_CONFIG_DIR`. It denies every action except `read`, `glob`
and `grep`, so OpenCode does not even offer the other tools to the model.
`plan` forbids edits, but its shell can still change files. `build` edits
files and runs commands without asking: maki's permission prompts do not
apply to what OpenCode does.

### Without maki

The tool runs the command below, which works the same from a shell.
`/path/to/maki-opencode` is a clone of this repository; the copy maki
installs is under `~/.local/share/maki/site/pack/core/maki-opencode/<commit>/`.

```sh
cd /tmp/rev-1234 &&
OPENCODE_CONFIG_DIR=/path/to/maki-opencode/opencode \
  opencode run --standalone --format json --archived \
  -m opencode/muse-ember-1.1-free --agent review \
  -- "Review change.diff. List defects with file:line." </dev/null |
  jq -r 'select(.type=="text").part.text, select(.type=="error").error.message'
```

`--format json` prints one JSON event per line. The answer is in the
`text` events, an error in an `error` event, and the exit status is 1 on an
error. Keep `--standalone`: OpenCode then runs its server inside this
process, so stopping the process also stops the commands it started. Without
it, the run goes through OpenCode's shared background service, which keeps
them running.

## Using the `opencode-cli` provider

Pick a model with `/model`, for example
`opencode-cli/deepseek-v4.1-flash-free`, or start maki with
`maki -m opencode-cli/muse-ember-1.1-free`. The provider lists the models
`opencode models` prints; those of OpenCode's own provider lose their
`opencode/` prefix.

Each message you send becomes one `opencode run` in maki's working
directory:

- **in build mode**, with the `build` agent: OpenCode edits files and runs
  commands without asking;
- **in plan mode**, with the read-only `review` agent.

OpenCode's answer appears as the model's answer, and each tool it called
appears in the thinking area, for example
`[opencode shell] ls -a ./work (completed)`. The next message continues the
same OpenCode session. When maki drops the request, on Esc or on exit, the
proxy stops OpenCode and the commands it started; in the tests this took
less than three seconds.

How it works: maki talks to a provider over HTTP, so the package starts
`proxy/opencode_proxy.py` on `127.0.0.1:51124`. The proxy maps each
conversation to the OpenCode session that produced it (by a hash of the
user and assistant text), and sends only the new message to that session.
The map is kept in `maki-opencode-sessions.json` in maki's state directory.
When the proxy does not know the history (another model answered before,
maki compacted the conversation, the map was removed), it starts a new
session and passes the earlier messages as context. Every maki on the
machine starts a proxy: the first one serves all of them, and another takes
the port over when that maki exits.

## Project context

- OpenCode reads the `AGENTS.md` of its working directory, and offers the
  skills it finds; on the test machine they included those of
  `~/.claude/skills`.
- It does not read `~/.config/maki/AGENTS.md`. The tool puts that file at
  the head of a new session. The provider puts there every "Project
  instructions" and "Global instructions" block of maki's system prompt,
  which hold the `AGENTS.md` files maki loaded for the project. A continued
  session does not get them a second time.
- Nothing else reaches OpenCode: not maki's system prompt, its memory notes
  or its todo list, and for the tool, not the conversation.
- A directory copied elsewhere, such as `/tmp/rev-1234`, has no
  `AGENTS.md`. Copy the project's file into it, or quote the rules in the
  prompt.

## Limits

### Usage limit

The free models have a usage limit that OpenCode does not publish. On the
test machine it was reached on 2026-12-16 after 66 prompts (94 model calls)
in under two hours. From then on every free model tried (DeepSeek, Muse
Ember, Big Pickle, Hy4, MiMo) answered:

```
provider.free-limit: Free usage limit reached. Connect a provider or subscribe to OpenCode Go to keep going, or switch models.
```

The limit covers all free models together, so switching to another free
model does not help. When it was reached the time to reset was not shown.
The tool reports this message as an error, and the provider as an HTTP 400
error that maki shows without retrying.

### Tools and permissions

- With the provider, maki's tools, permission prompts, plan file, todo list
  and subagents are not used. OpenCode's own tools act on the working
  directory.
- In plan mode the `review` agent can read and search, but cannot run a
  read-only command such as `git log`, and does not write maki's plan file.
- Images in a message are replaced by `[image omitted]`.
- The provider sends maki's process working directory, not a directory
  changed later inside a session.

### Retries and timeouts

- **A retried request runs OpenCode again.** maki retries a request when the
  connection times out or the proxy answers 429 or 5xx. Each retry is a new
  `opencode run`, so in build mode the commands of the first attempt can run
  a second time.
- **Keep both maki stream timeouts above 10 seconds.** While OpenCode works,
  the proxy sends an empty chunk every 10 seconds. With the stand-in for
  OpenCode from `tests/`, a 90-second turn went through with
  `provider.low_speed_timeout_secs = 20` and `stream_timeout_secs = 60`.
  With `low_speed_timeout_secs = 8`, maki cut a 30-second turn every time
  and retried it, starting OpenCode ten times in three minutes.
- An error OpenCode reports after it has started to answer is appended to
  the answer as `[opencode error] ...`; maki sees a normal answer.
- If maki uses the selected model for a subagent or a session title, each of
  those requests is also an `opencode run`.

### Free models and data

OpenCode offers each free model for a limited time; `opencode models`
prints the current ones. What happens to prompts depends on the model. From
[OpenCode's model page](https://opencode.ai/docs/console/models/), read on
2026-12-16:

| Model | Context / output (models.dev) | Prompts |
| --- | --- | --- |
| `deepseek-v4.1-flash-free` | 200,000 / 32,000 tokens | not kept, not used for training |
| `muse-ember-1.1-free` | 1,048,576 / 270,000 tokens | kept 30 days, not used for training |

Big Pickle, Tidepool Alpha, Iceman and Flint may keep prompts and use them to
improve the model, and NVIDIA logs the Nemotron models. Send no secrets to
those models. No window is configured by hand: the proxy reads each model's
limit from models.dev and serves it as `context_length` in its `/models`
listing, which maki uses to decide when to compact. The catalog is fetched at
most once an hour. When a fetch fails, the last limits read stay in use, and a
model without a known limit gets the provider's 200,000-token fallback.
`MAKI_OPENCODE_MODELS_DEV_URL` overrides the source with another URL or a file.

## Troubleshooting

| Message | Cause and fix |
| --- | --- |
| `model "opencode-cli/..." is not allowed by provider model policy` | Add `"opencode-cli/*"` to `provider.allowed_models`. |
| `warning: maki-opencode: permission approval is required for run` | Run `/reload` or restart maki and approve the package. |
| `provider.free-limit: Free usage limit reached` | See [Usage limit](#usage-limit). |
| `provider.no-route: Model unavailable: opencode/...` | The id is not in `opencode models`, or `OPENCODE_DISABLE_FREE_MODELS` is set in the environment. |
| `could not start opencode (is it on PATH? ...)` from the tool, `cannot start opencode` from the provider | Install OpenCode, or start maki from a shell whose `PATH` contains it. |

The proxy writes one line per request to maki's log
(`~/.local/logs/maki/maki.log` on macOS), for example
`maki-opencode proxy: opencode/deepseek-v4.1-flash-free agent=build session=new cwd=/path`.
To see the requests maki sends, start maki with
`MAKI_OPENCODE_DUMP=/tmp/requests.jsonl` in the environment: the proxy
appends each request body to that file, system prompt included.

## Files

| Path | Role |
| --- | --- |
| `plugin/maki_opencode.lua` | the `opencode` tool |
| `plugin/opencode_provider.lua` | registers `opencode-cli` and starts the proxy |
| `proxy/opencode_proxy.py` | the proxy between maki and `opencode run` |
| `opencode/agents/review.md` | the read-only `review` agent |
| `tests/` | proxy tests and a stand-in for the `opencode` program |

## Tests

```sh
python3 -m unittest discover -s tests
```

The tests start the proxy with `tests/fake_opencode.py` in place of
OpenCode (`MAKI_OPENCODE_BIN`) and need no network or account. They cover
streaming, session continuation, unknown history, plan mode, maki's
instructions, error statuses, images and the port takeover. The Lua files
have no automated test; they were checked by running maki with `maki -p`.

## License

MIT, see `LICENSE`.
