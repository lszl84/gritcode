# Gritcode

**The AI coding agent that fits in 16 MB.** A native desktop agent harness for DeepSeek V4, written in C++20 with wxWidgets. There's no Electron and no browser tab.

**[gritcode.ai](https://gritcode.ai)** · [Download](https://github.com/lszl84/gritcode/releases/latest) · [Features](https://gritcode.ai/features/) · [Compare](https://gritcode.ai/compare/) · [♥ Sponsor](https://gritcode.ai/sponsor/)

Runs [DeepSeek](https://platform.deepseek.com/) V4 Pro and V4.1 Flash or [Mistral](https://mistral.ai/) 5 Flash, 5 Nano and Large with your API key, or free models through the [Kilo Gateway](https://kilo.ai/docs/gateway) with no key and no sign-up. It can also run [models on your own machine](#local-models), and Claude through your own [Claude Code](#claude) install.

![Gritcode: importing a .gritsession and replaying its prompts in a new project (2× speed)](assets/screencast-clip.gif)

## Download

| Platform | Package | Requirements |
|---|---|---|
| macOS | `.dmg` (signed) | macOS 14 or later, Apple Silicon |
| Linux | `.deb` | Ubuntu 24.04 or later / Debian (built on Ubuntu 24.04) |
| Arch Linux / Omarchy | `.pkg.tar.zst` | x86_64; install with `sudo pacman -U` |

Get them from the [latest release](https://github.com/lszl84/gritcode/releases/latest). On other distributions, [build from source](#build-from-source).

## Features

- **An agent with real tools:** bash, read, write and edit files, list, grep, web search and URL fetch, with collapsible tool-call cards and thinking blocks
- **▶ Play:** the agent saves your project's run command, then one click builds and runs it with no AI round-trip. Output lands in the chat.
- **Built-in editor:** a file tree plus tree-sitter syntax highlighting, smart indentation and save
- **Threads:** several conversations per folder, all running at once, so an unrelated task starts with a clean context. Switch between them in the left pane; a mark tells you when one finished or failed while you were elsewhere.
- **Subagents:** DeepSeek, Mistral and Kilo models can hand work to subagents running in the background, and Claude Code's own subagents show up too. Each one is a thread under its parent that you can open and follow live.
- **Project brief:** the first new thread in a folder writes a short brief of the project, and every new thread starts with it
- **Sessions:** history in SQLite. Export a thread to a `.gritsession` file (images included) and replay its prompts in a new project.
- **Cross-project memory:** full-text search over past conversations, available to the agent through `grit_history_search` and `grit_history_fetch`, across all projects or just the folder's other threads
- **Cheap long sessions:** compaction only near the context limit, a token-budgeted tail and chained summaries
- **Vision:** drag screenshots into the message box
- **Streaming markdown:** headings, tables and code blocks render live
- **Native:** the Tahoe look on macOS and GTK on Linux, following your dark/light theme. API keys are stored in the OS keyring.

## Small on purpose

| | Gritcode | OpenCode (TUI) | Claude desktop | Cursor |
|---|---|---|---|---|
| App size on disk | **15.7 MB** | 143 MB | 892 MB | 1.36 GB |
| RAM at rest | **58 MB** | 383 MB | ~1.8 GB | ~1.6 GB |

<sub>Measured on an Apple Silicon Mac on 14 Sep 2026 (OpenCode 1.18.30); Gritcode's app size was measured again on 20 Dec 2026 (v0.7.1). RAM is the macOS physical memory footprint summed over each app's processes, while idle. More at [gritcode.ai/compare](https://gritcode.ai/compare/).</sub>

## Build from source

```bash
git clone https://github.com/lszl84/gritcode.git && cd gritcode

# Linux (Debian/Ubuntu)
sudo apt install build-essential clang cmake ninja-build pkg-config \
    libwxgtk3.2-dev libgtk-3-dev libcurl4-openssl-dev \
    libsqlite3-dev libsecret-1-dev
cmake --preset release
cmake --build --preset release
./build/gritcode

# macOS
brew install cmake ninja
cmake --preset release
cmake --build --preset release
open ./build/gritcode.app
```

On other Linux distributions, install the equivalent development packages for wxWidgets 3.2 or later (GTK 3), GTK 3, libcurl, SQLite and libsecret. On macOS, wxWidgets is built statically from source, so the `.app` has no Homebrew dependencies.

## Several windows

Start Gritcode again to get another window. On macOS use **File → New Window** (⌘N), or right-click the Dock icon and pick **New Window**: it opens on a new thread in the same folder. Each window is a separate instance, so closing one leaves the others running.

## API keys

Click the ⚙ gear button in the bottom toolbar to open Settings, then paste your DeepSeek API key ([get one here](https://platform.deepseek.com/)) or your Mistral API key ([get one here](https://console.mistral.ai/api-keys)). Keys are stored in the OS keyring: the macOS Keychain or the Linux Secret Service. Kilo Free needs no key.

To keep Mistral inference in Europe, tick **Use Mistral's EU endpoint** in Settings. Requests then go to `api.eu.mistral.ai`, which Mistral runs in data centres in EU and EFTA countries, bills 10% higher and serves only the models hosted there. Without it they go to Mistral's global endpoint, which commits to no location.

## Local models

Gritcode works with any server that has an OpenAI-compatible API, such as oMLX, LM Studio, llama.cpp, Ollama or vLLM. In Settings, open the **Local** tab, enter the server's address (for example `localhost:8080`) and press **Check** to see its models. They then appear in the Model dropdown as **Local: …**. Pick a model that supports tool calls.

In long threads, gritcode only adds to what it already sent a local server, so the server can reuse what it has read instead of reading the whole conversation again. Old tool outputs are shortened only when the context is full. If a model's step comes back empty or as an invalid tool call, gritcode asks it to try again, up to three times in a row.

If the server runs out of memory, for example because another program needs it, the turn waits and tries again until there is enough. Press Escape to stop waiting, or turn this off in the **Local** tab.

A thread on a local model sends its messages, images, subagents and project brief only to that server. If the server is down, the turn fails with a message instead of moving to a hosted model. The agent's web search and URL fetch tools still use the internet.

When the server says a model has vision (oMLX does), it sees images directly: the ones you attach, and the ones the agent opens itself, such as a screenshot of its work. The last few stay in the conversation, and older ones are replaced by their path, so the model can open them again. If the server says a model takes only text, Gritcode warns you when you attach an image.

A model gets the full context size its server reports, or 32K when the server reports none. LM Studio and Ollama report it once a model is loaded, so Gritcode asks again after the first reply. Gritcode summarizes the older part of a conversation only when it gets close to that. If long threads get slow or run out of memory, set a smaller context on the server.

## Claude

The Model dropdown also offers **Claude (Opus 5.5)** and **Claude (Sonnet 5)**. These run your installed [Claude Code](https://code.claude.com/docs/en/setup) (the `claude` command) headlessly, so you need Claude Code installed and signed in: run `claude` once in a terminal and log in. Gritcode never sees your Claude credentials; usage goes to your own Claude account or API key.

With Claude selected, Claude Code runs its own agent loop and tools (Bash, Read, Edit, …), and Gritcode shows them in the chat. As with Gritcode's own agent, tools run without confirmation prompts. The ▶ Play button works the same with Claude: Gritcode gives Claude its `run_project` tool so it can set up the run command. Each Gritcode thread resumes its own Claude Code session, and when you switch models mid-thread the other model gets a transcript of what happened. Claude Code's subagents appear as threads under the one that started them. The project brief is written with Sonnet through the same Claude Code install, so nothing goes to another provider. Claude's effort level is in Settings.

## Support Gritcode

Gritcode is free, open source and built by one developer. If it saves you time:

- ♥ [Sponsor the project on GitHub Sponsors](https://github.com/sponsors/lszl84)
- Support the author on [Patreon](https://patreon.com/LukeDevMindscape)
- ⭐ Star the repo and tell a friend

## License

GPLv3. See [LICENSE](LICENSE).
