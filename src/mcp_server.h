#pragma once
#include <atomic>
#include <functional>
#include <mutex>
#include <nlohmann/json.hpp>
#include <string>
#include <thread>

// TCP JSON-RPC server for programmatic control of a running gritcode
// instance. The server lives on a background thread; methods are dispatched
// via callbacks the GUI registers, and the callbacks themselves marshal
// onto the GUI thread via wxFrame::CallAfter when they need to mutate UI.
//
// Wire protocol: newline-delimited JSON-RPC 2.0.
// Default port: 8765. If unavailable, falls back to 8766..8770; the
// GRIT_MCP_PORT environment variable pins one port instead.
struct MCPCallbacks {
    // Returns a JSON status object. Should include at least
    // {streaming: bool, blocks: int}.
    std::function<nlohmann::json()> getStatus;

    // Returns the rendered conversation as an array of
    // {role, type, text} objects.
    std::function<nlohmann::json()> getConversation;

    // Returns {text: <last assistant message>}.
    std::function<nlohmann::json()> getLastAssistant;

    // Inject text as if the user typed it and pressed Enter. Returns
    // {sent: true} on success, or {sent: false, reason: "<why>"} if the
    // message can't be processed right now (e.g. a turn is already streaming).
    std::function<nlohmann::json(const std::string&)> sendMessage;

    // Cancel the in-flight web request (if any).
    std::function<void()> cancelRequest;

    // Returns a JSON array describing the rendered block list — type, sizes,
    // and per-type previews. Used to verify rendering programmatically.
    std::function<nlohmann::json()> getBlocks;

    // Toggle a ToolCall block's expanded state by index. Index out of range or
    // wrong type is silently ignored.
    std::function<void(int)> toggleTool;

    // Returns {sessions: [{id, cwd, lastUsed}, ...], activeCwd}.
    std::function<nlohmann::json()> listSessions;

    // Switch the active session to the given cwd (loads from disk + restores
    // canvas, or seeds a fresh one if the cwd has no saved session yet).
    // Returns {ok: bool, reason?: string}.
    std::function<nlohmann::json(const std::string&)> switchSession;

    // Create a fresh session for $HOME (default cwd) without prompting.
    // Interactive new-session flow goes through the directory dialog instead.
    std::function<nlohmann::json()> newSession;

    // Threads. listThreads returns {threads: [{id, cwd, title, lastUsed,
    // loaded, running, failed, unseen}, ...], activeId}; `failed` marks a
    // background failure not yet viewed. newThread adds an empty
    // thread in `cwd` (the active folder when empty) and makes it active;
    // selectThread makes thread `id` active. Both return {ok, ...}; every
    // other method acts on the active thread.
    std::function<nlohmann::json()> listThreads;
    std::function<nlohmann::json(const std::string&)> newThread;
    std::function<nlohmann::json(const std::string&)> selectThread;

    // Set the active model by dropdown index (0=Kilo Free, then the
    // DeepSeek, Mistral, Claude and local models; getPreferences lists the rows).
    // Persists via wxConfig. Returns {ok, modelIndex}.
    // Test hook for driving the provider switch programmatically.
    std::function<nlohmann::json(int)> setModel;

    // Returns {modelIndex, models, hasDeepseekKey, hasMistralKey,
    // mistralEuEndpoint, localServer, localMemoryWait, enableGritHistory} — non-secret preferences snapshot
    // useful for verifying persistence and key-presence in tests. The actual
    // key values are never returned over MCP.
    std::function<nlohmann::json()> getPreferences;

    // Turn Mistral's EU endpoint on or off, as the Settings checkbox does:
    // persisted, and the model list is fetched again from the endpoint now in
    // use. Returns {ok, mistralEuEndpoint}. Test hook.
    std::function<nlohmann::json(bool)> setMistralEu;

    // Set the local model server's address, as the Settings field does: saved
    // in its normalized form, and its model list is fetched. Empty removes
    // it. Returns {ok, localServer}. Test hook.
    std::function<nlohmann::json(const std::string&)> setLocalServer;

    // Set whether local turns wait for memory, as the Settings checkbox does.
    // Returns {ok, localMemoryWait}. Test hook.
    std::function<nlohmann::json(bool)> setLocalMemoryWait;

    // Test-only selection drivers. Let MCP-driven tests exercise the same
    // HitTest / selection state the mouse events use, without simulating
    // OS-level pointer events.
    //   hitTest(x, y)   → {block, offset, valid}
    //   getSelection()  → {anchorBlock, anchorOff, caretBlock, caretOff, text}
    //   setSelection(anchorBlock, anchorOff, caretBlock, caretOff)
    //   getGeometry()   → [{index, yTop, height, type}, ...]
    //   simulateDrag(x1,y1,x2,y2,steps) → trace of (x,y,block,offset) per step
    std::function<nlohmann::json(int, int)> hitTest;
    std::function<nlohmann::json()> getSelection;
    std::function<nlohmann::json(int, int, int, int)> setSelection;
    std::function<nlohmann::json()> getGeometry;
    std::function<nlohmann::json(int, int, int, int, int)> simulateDrag;

    // Export the current session to a .gritsession file at the given path.
    // Returns {ok: bool, messageCount: int, error?: string}.
    std::function<nlohmann::json(const std::string&)> exportSession;

    // Import a .gritsession file from the given path. Returns
    // {ok: bool, promptCount: int, error?: string}.
    std::function<nlohmann::json(const std::string&)> importSession;

    // Press the ▶ Play button, exactly as a click would. Returns
    // {started: false, reason: "streaming"} while a turn is in flight.
    std::function<nlohmann::json()> play;

    // Put `text` in the input box without sending it, as typing would, and
    // attach the image files `images`, as dropping them on the window would.
    std::function<nlohmann::json(const std::string& text,
                                 const std::vector<std::string>& images)> setInput;

    // Toggle a side panel ("editor", "import" or "threads") as its toolbar
    // button would, then return getPanes().
    std::function<nlohmann::json(const std::string&)> togglePanel;

    // Pixel widths of the window client area and each visible pane:
    // {window, threads, import, chat, editor} (0 for a hidden pane), and the
    // thread pane's rows (threadRows: id, title, detail, child).
    std::function<nlohmann::json()> getPanes;

    // Scroll the chat so block `index` is at the top; returns {ok}.
    std::function<nlohmann::json(int)> scrollToBlock;

    // Verify the chat layout cache: {blocks, stale: [[index, stored, real]]}
    // for blocks whose stored height disagrees with a fresh measurement.
    std::function<nlohmann::json()> checkLayout;
};

class MCPServer {
public:
    MCPServer();
    ~MCPServer();

    void Start(MCPCallbacks callbacks);
    void Stop();
    int Port() const { return port_; }

private:
    void ServerLoop();
    void HandleClient(int clientFd);
    nlohmann::json HandleRequest(const nlohmann::json& request);

    MCPCallbacks cb_;
    std::thread thread_;
    std::atomic<bool> running_{false};
    int serverFd_ = -1;
    int port_ = 0;
    std::mutex cbMutex_;
};
