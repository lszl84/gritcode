#pragma once
#include <wx/string.h>
#include <string>

// Facade over wxConfig (plaintext app prefs) and wxSecretStore (OS-backed
// secrets). Non-secret state — last selected model, future UI toggles — goes
// through wxConfig at ~/.gritcode/gritcode.conf. API keys go through
// wxSecretStore, which on Linux talks to libsecret (gnome-keyring/kwallet).
//
// A known gnome-keyring bug on Debian/XFCE/lightdm (first login after a fresh
// install) leaves the daemon in a state where it reports a default collection
// path but the object doesn't exist.  libsecret's sync store call hangs
// forever in that case.  We detect this ("keyring broken") via a quick D-Bus
// probe and fall back to storing the API key in the app's wxFileConfig as
// plaintext, with an explicit warning to the user.
//
// All methods are safe to call before Init(); the wxConfig calls just
// auto-create the singleton on first use. Init() exists so we can override
// the app name once at startup and so the secret store handle is checked
// up front (its IsOk() can be false if the user has no keyring daemon).
class Preferences {
public:
    // Install the global wxConfig singleton with our app name. Idempotent.
    static void Init();

    // ---- non-secret prefs (wxConfig) ----

    // Resolves the effective model index (see RouteForIndex in chat_frame.cpp;
    // not a dropdown row). If the user has never explicitly picked a model,
    // defaults to DeepSeek Pro (2) when a DeepSeek API key is stored, to the
    // first Mistral model when only a Mistral key is, otherwise to Kilo Free
    // (0). Once the user changes the dropdown, that choice sticks
    // permanently.
    static int  GetLastModelIndex();
    static void SetLastModelIndex(int idx);

    // Whether the agent may see and call grit_history_search/fetch.
    // Defaults to true. When false, those tools are omitted from every
    // request's "tools" array and DispatchTool rejects them with an error,
    // so an exported/shared session never surfaces the local user's
    // cross-project history. Persisted in wxConfig across sessions.
    static bool GetEnableGritHistory();
    static void SetEnableGritHistory(bool enabled);

    // Whether the left pane shows the thread list rather than the session
    // reference. Defaults to false.
    static bool GetLeftPaneThreads();
    static void SetLeftPaneThreads(bool threads);

    // DeepSeek reasoning effort, sent as `reasoning_effort` on every DeepSeek
    // chat request: "high" (DeepSeek's own default, and ours) or "max".
    // Anything else stored in the config reads back as "high".
    static wxString GetReasoningEffort();
    static void     SetReasoningEffort(const wxString& effort);

    // Whether Mistral requests go to its EU endpoint (api.eu.mistral.ai,
    // inference in EU and EFTA data centres) rather than the global one,
    // which commits to no location. Defaults to false. Read for each
    // request, so a change applies from the next one.
    static bool GetMistralEuEndpoint();
    static void SetMistralEuEndpoint(bool eu);

    // Claude Code effort, passed as `claude --effort`: "low", "medium",
    // "high", "xhigh" or "max". Empty (the default) passes no flag, so
    // Claude Code uses its own default for the model.
    static wxString GetClaudeEffort();
    static void     SetClaudeEffort(const wxString& effort);

    // The local model server's base URL as NormalizeLocalServer makes it
    // ("http://localhost:8080/v1"), or empty when none is set up. Read for
    // each request.
    static std::string GetLocalServer();
    static void        SetLocalServer(const std::string& baseUrl);

    // Whether a turn on a local model waits and tries again when the server is
    // out of memory, instead of ending with its error. Defaults to true.
    static bool GetLocalMemoryWait();
    static void SetLocalMemoryWait(bool wait);

    // The local model picked last. A saved model index only says that it was
    // a local one: the server's list changes, so the id is what names it.
    static std::string GetLocalModelId();
    static void        SetLocalModelId(const std::string& id);
    // The context window (tokens) a server gave for a model, or 0. Some
    // servers tell it only while the model is loaded.
    static int  GetLocalModelWindow(const std::string& server, const std::string& id);
    static void SetLocalModelWindow(const std::string& server, const std::string& id, int tokens);
    // Takes over the one window 0.8.0 saved. Call once at startup.
    static void MigrateLocalModelWindow();

    // ---- API keys (wxSecretStore) ----

    enum class Provider {
        DeepSeek,
        Mistral,
        Local,  // optional: most local servers take no key
    };

    // Returns empty wxString if no key is stored or the secret store is
    // unavailable.  Checks the OS keyring only — does NOT fall back to
    // the plaintext store.  Use HasApiKey() for a combined check.
    static wxString GetApiKey(Provider p);

    // Stores `key` for the provider in the OS keyring.  An empty key
    // deletes the entry.  Returns false if the secret store is
    // unavailable or the operation failed; the settings dialog surfaces
    // this to the user.
    //
    // IMPORTANT: this call blocks the calling thread.  If the keyring is
    // in the broken-first-launch state it will hang forever.  Callers
    // MUST check IsKeyringBroken() first and avoid this path when true.
    static bool SetApiKey(Provider p, const wxString& key);

    // Combined check: true if a key exists in the OS keyring *or* the
    // plaintext fallback store.
    static bool HasApiKey(Provider p);

    // ---- keyring-health probe (libsecret / GDBus) ----

    // Returns true when the gnome-keyring daemon is in the known
    // broken-first-launch state: the default-collection alias resolves
    // to an object path, but the object itself doesn't exist.
    // On healthy systems (or after a reboot) this returns false.
    // Always returns false on non-Linux or when wxUSE_SECRETSTORE is 1.
    static bool IsKeyringBroken();

    // ---- plaintext fallback (wxFileConfig) ----

    // Store/retrieve the API key in the app's plaintext config file.
    // Used when the system keyring is unavailable or broken, with the
    // user's explicit consent.
    static bool     SetApiKeyPlaintext(Provider p, const wxString& key);
    static wxString GetApiKeyPlaintext(Provider p);
};
