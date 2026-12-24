#include "settings_dialog.h"
#include "claude_agent.h"
#include "local_models.h"
#include "preferences.h"
#include <wx/button.h>
#include <wx/sizer.h>
#include <wx/stattext.h>
#include <wx/hyperlink.h>
#include <wx/msgdlg.h>
#include <wx/notebook.h>
#include <wx/panel.h>
#include <algorithm>
#include <cstdlib>
#include <mutex>
#include <thread>

// Handoff between the dialog and its background lookups. A lookup can
// outlive the dialog, so it reports through `target`, which the dialog clears
// (under `mu`) when it closes.
struct SettingsProbeState {
    std::mutex mu;
    SettingsDialog* target = nullptr;
};

namespace {

// Claude Code effort levels, in dropdown order. "" is Claude Code's own
// default and passes no --effort flag.
struct EffortLevel {
    const char* value;
    const char* label;
};
const EffortLevel kClaudeEfforts[] = {
    {"", "Default"}, {"low", "Low"}, {"medium", "Medium"},
    {"high", "High"}, {"xhigh", "Extra high"}, {"max", "Max"},
};

// Choices for the most context to use with a local model; 0 goes by what the
// server reports.
struct ContextLimit {
    int tokens;
    const char* label;
};
const ContextLimit kContextLimits[] = {
    {0, "Automatic"}, {32'768, "32K"}, {65'536, "64K"}, {131'072, "128K"}, {262'144, "256K"},
};

constexpr int kMargin = 12;

}  // namespace

SettingsDialog::SettingsDialog(wxWindow* parent, Page page)
    : wxDialog(parent, wxID_ANY, "Settings",
               wxDefaultPosition, wxDefaultSize,
               wxDEFAULT_DIALOG_STYLE | wxRESIZE_BORDER),
      probe_(std::make_shared<SettingsProbeState>()) {
    probe_->target = this;

    auto* outer = new wxBoxSizer(wxVERTICAL);
    book_ = new wxNotebook(this, wxID_ANY);
    outer->Add(book_, 1, wxEXPAND | wxLEFT | wxRIGHT | wxTOP, kMargin);

    // ---- DeepSeek ----
    wxWindow* tab = nullptr;
    wxSizer* sizer = AddPage(tab, "DeepSeek");
    AddKeyField(tab, sizer, Preferences::Provider::DeepSeek, "API key:",
                "Get an API key at platform.deepseek.com",
                "https://platform.deepseek.com/");

    auto* effortRow = new wxBoxSizer(wxHORIZONTAL);
    auto* effortLabel = new wxStaticText(tab, wxID_ANY, "Reasoning effort:");
    effortChoice_ = new wxChoice(tab, wxID_ANY);
    effortChoice_->Append("High");
    effortChoice_->Append("Max");
    // The best size of a choice with short labels is too narrow on macOS
    // (the popup chevron eats the text); give it room like sessionChoice_.
    effortChoice_->SetMinSize(FromDIP(wxSize(110, -1)));
    effortChoice_->SetSelection(
        Preferences::GetReasoningEffort() == "max" ? 1 : 0);
    effortChoice_->SetToolTip(
        "How hard DeepSeek thinks before answering. High is DeepSeek's "
        "default. Max can do better on hard coding tasks but is slower and "
        "uses more reasoning tokens.");
    effortRow->Add(effortLabel, 0, wxALIGN_CENTER_VERTICAL);
    effortRow->Add(effortChoice_, 0, wxALIGN_CENTER_VERTICAL | wxLEFT, 8);
    sizer->Add(effortRow, 0, wxLEFT | wxRIGHT | wxTOP, kMargin);
    sizer->AddSpacer(kMargin);

    // ---- Mistral ----
    sizer = AddPage(tab, "Mistral");
    AddKeyField(tab, sizer, Preferences::Provider::Mistral, "API key:",
                "Get an API key at console.mistral.ai",
                "https://console.mistral.ai/api-keys");

    mistralEuCb_ = new wxCheckBox(tab, wxID_ANY, "Use Mistral's EU endpoint");
    mistralEuCb_->SetValue(Preferences::GetMistralEuEndpoint());
    mistralEuCb_->SetToolTip(
        "Sends Mistral requests to api.eu.mistral.ai, which runs the model in "
        "data centres in EU and EFTA countries. Mistral bills this endpoint "
        "10% more and serves only the models hosted there. When off, requests "
        "go to the global endpoint, where Mistral commits to no location.");
    sizer->Add(mistralEuCb_, 0, wxLEFT | wxRIGHT | wxTOP, kMargin);
    sizer->AddSpacer(kMargin);

    // ---- Claude ----
    sizer = AddPage(tab, "Claude");
    wxFont smaller = GetFont();
    smaller.SetPointSize(smaller.GetPointSize() - 1);

    // Gritcode drives the user's own Claude Code install and never handles
    // Claude credentials, so sign-in happens in Claude Code itself.
    auto* claudeInfo = new wxStaticText(tab, wxID_ANY,
        "Uses your installed Claude Code (the claude command).\n"
        "Sign in by running claude in a terminal first.");
    sizer->Add(claudeInfo, 0, wxLEFT | wxRIGHT | wxTOP, kMargin);

    // Filled in by OnClaudeProbed. Ellipsized so a long install path can't
    // widen the dialog after it is already on screen.
    claudeStatus_ = new wxStaticText(tab, wxID_ANY,
        wxString::FromUTF8("Looking for Claude Code\xE2\x80\xA6"),
        wxDefaultPosition, wxDefaultSize,
        wxST_NO_AUTORESIZE | wxST_ELLIPSIZE_MIDDLE);
    claudeStatus_->SetFont(smaller);
    claudeInstallLink_ = new wxHyperlinkCtrl(tab, wxID_ANY,
        "Claude Code not found - install it",
        "https://code.claude.com/docs/en/setup");
    claudeInstallLink_->Hide();
    sizer->AddSpacer(4);
    sizer->Add(claudeStatus_, 0, wxEXPAND | wxLEFT | wxRIGHT, kMargin);
    sizer->Add(claudeInstallLink_, 0, wxLEFT | wxRIGHT, kMargin);

    auto* claudeEffortRow = new wxBoxSizer(wxHORIZONTAL);
    auto* claudeEffortLabel = new wxStaticText(tab, wxID_ANY, "Effort:");
    claudeEffortChoice_ = new wxChoice(tab, wxID_ANY);
    const wxString currentEffort = Preferences::GetClaudeEffort();
    int effortSel = 0;
    for (int i = 0; i < (int)(sizeof(kClaudeEfforts) / sizeof(kClaudeEfforts[0])); ++i) {
        claudeEffortChoice_->Append(kClaudeEfforts[i].label);
        if (currentEffort == kClaudeEfforts[i].value) effortSel = i;
    }
    claudeEffortChoice_->SetMinSize(FromDIP(wxSize(110, -1)));
    claudeEffortChoice_->SetSelection(effortSel);
    claudeEffortChoice_->SetToolTip(
        "How hard Claude thinks before answering. Default uses Claude Code's "
        "own setting for the model. Higher levels can do better on hard tasks "
        "but are slower and use more of your Claude usage.");
    claudeEffortRow->Add(claudeEffortLabel, 0, wxALIGN_CENTER_VERTICAL);
    claudeEffortRow->Add(claudeEffortChoice_, 0, wxALIGN_CENTER_VERTICAL | wxLEFT, 8);
    sizer->Add(claudeEffortRow, 0, wxLEFT | wxRIGHT | wxTOP, kMargin);
    sizer->AddSpacer(kMargin);

    AddLocalPage();

    // ---- Agent tools ----
    sizer = AddPage(tab, "Tools");
    gritHistoryCb_ = new wxCheckBox(tab, wxID_ANY,
        "Enable Grit History tools");
    gritHistoryCb_->SetValue(Preferences::GetEnableGritHistory());
    // The explanation lives in a tooltip: as a static label it set the
    // dialog's minimum width and didn't reflow on resize.
    gritHistoryCb_->SetToolTip(
        "Lets the agent search your past gritcode sessions across projects "
        "(grit_history_search/fetch). Turn off for self-contained sessions "
        "that can be exported and shared without referencing your other work.");
    sizer->Add(gritHistoryCb_, 0, wxLEFT | wxRIGHT | wxTOP, kMargin);
    sizer->AddSpacer(kMargin);

    // ---- Where keys go, for every tab with one ----
    // Snapshot the keyring health so the hint is consistent for the
    // lifetime of this dialog instance (even if the daemon state changes
    // mid-session, which it normally shouldn't).
    keyringWasBroken_ = Preferences::IsKeyringBroken();
    hint_ = new wxStaticText(this, wxID_ANY, "");
    hint_->SetFont(smaller);
    if (keyringWasBroken_) {
        hint_->SetLabel(
            "System keyring not fully initialized - "
            "known issue on some Debian-based systems on first login.\n"
            "Keys will be stored in the application settings file\n"
            "(~/.gritcode/gritcode.conf) in plaintext.");
    } else {
        hint_->SetLabel("API keys are stored securely in your system keyring.");
    }
    outer->Add(hint_, 0, wxLEFT | wxRIGHT | wxTOP, kMargin);

    // ---- Buttons ----
    auto* btns = CreateButtonSizer(wxOK | wxCANCEL);
    if (btns) outer->Add(btns, 0, wxEXPAND | wxALL, kMargin);

    book_->SetSelection((size_t)page);
    SetSizerAndFit(outer);
    SetMinSize(GetSize());

    Bind(wxEVT_BUTTON, &SettingsDialog::OnSave, this, wxID_OK);
    // By index: keyFields_ is complete, and ToggleShow replaces a field's
    // control.
    for (size_t i = 0; i < keyFields_.size(); ++i) {
        keyFields_[i].show->Bind(wxEVT_CHECKBOX, [this, i](wxCommandEvent&) {
            ToggleShow(keyFields_[i]);
        });
    }

    StartClaudeProbe();
    if (!localServer_->IsEmpty()) CheckLocalServer();
}

wxSizer* SettingsDialog::AddPage(wxWindow*& page, const wxString& title) {
    page = new wxPanel(book_);
    auto* sizer = new wxBoxSizer(wxVERTICAL);
    page->SetSizer(sizer);
    book_->AddPage(page, title);
    return sizer;
}

void SettingsDialog::AddLocalPage() {
    wxWindow* tab = nullptr;
    wxSizer* sizer = AddPage(tab, "Local");
    auto* info = new wxStaticText(tab, wxID_ANY,
        "Models on your own machine or network, from any server with an\n"
        "OpenAI-compatible API: oMLX, LM Studio, llama.cpp, Ollama, vLLM.");
    sizer->Add(info, 0, wxLEFT | wxRIGHT | wxTOP, kMargin);

    sizer->Add(new wxStaticText(tab, wxID_ANY, "Server address:"), 0,
               wxLEFT | wxRIGHT | wxTOP, kMargin);
    auto* row = new wxBoxSizer(wxHORIZONTAL);
    localServer_ = new wxTextCtrl(tab, wxID_ANY,
                                  wxString::FromUTF8(Preferences::GetLocalServer()));
    localServer_->SetHint("localhost:8080");
    auto* check = new wxButton(tab, wxID_ANY, "Check");
    check->Bind(wxEVT_BUTTON, [this](wxCommandEvent&) { CheckLocalServer(); });
    row->Add(localServer_, 1, wxALIGN_CENTER_VERTICAL);
    row->Add(check, 0, wxALIGN_CENTER_VERTICAL | wxLEFT, 8);
    sizer->Add(row, 0, wxEXPAND | wxLEFT | wxRIGHT | wxTOP, kMargin);

    // Ellipsized, with the whole text in its tooltip: see claudeStatus_.
    localStatus_ = new wxStaticText(tab, wxID_ANY, " ", wxDefaultPosition, wxDefaultSize,
                                    wxST_NO_AUTORESIZE | wxST_ELLIPSIZE_END);
    wxFont smaller = GetFont();
    smaller.SetPointSize(smaller.GetPointSize() - 1);
    localStatus_->SetFont(smaller);
    sizer->AddSpacer(4);
    sizer->Add(localStatus_, 0, wxEXPAND | wxLEFT | wxRIGHT, kMargin);

    AddKeyField(tab, sizer, Preferences::Provider::Local, "API key, if your server asks for one:");

    auto* limitRow = new wxBoxSizer(wxHORIZONTAL);
    localLimitChoice_ = new wxChoice(tab, wxID_ANY);
    const int current = Preferences::GetLocalContextLimit();
    int sel = 0;
    for (const ContextLimit& l : kContextLimits) {
        const int i = localLimitChoice_->Append(l.label);
        if (l.tokens == current) sel = i;
    }
    localLimitChoice_->SetSelection(sel);
    localLimitChoice_->SetMinSize(FromDIP(wxSize(110, -1)));
    localLimitChoice_->SetToolTip(
        "How much of a conversation the model gets before gritcode summarizes "
        "the older part. Automatic uses the context size the server reports, "
        "or 32K when it reports none. Set a limit when the model gets slow or "
        "runs out of memory in long threads, and no more than the context "
        "size your server is set to.");
    limitRow->Add(new wxStaticText(tab, wxID_ANY, "Context limit:"), 0, wxALIGN_CENTER_VERTICAL);
    limitRow->Add(localLimitChoice_, 0, wxALIGN_CENTER_VERTICAL | wxLEFT, 8);
    sizer->Add(limitRow, 0, wxLEFT | wxRIGHT | wxTOP, kMargin);
    sizer->AddSpacer(kMargin);
}

void SettingsDialog::AddKeyField(wxWindow* page, wxSizer* sizer,
                                 Preferences::Provider provider, const wxString& label,
                                 const wxString& linkLabel, const wxString& linkUrl) {
    auto* keyLabel = new wxStaticText(page, wxID_ANY, label);
    sizer->Add(keyLabel, 0, wxLEFT | wxRIGHT | wxTOP, kMargin);

    auto* keyRow = new wxBoxSizer(wxHORIZONTAL);
    // Pre-fill with the existing key so the user can see they have one set
    // (masked) and can edit it.  Show toggle reveals plaintext.
    wxString existing = Preferences::GetApiKey(provider);
    if (existing.IsEmpty()) existing = Preferences::GetApiKeyPlaintext(provider);
    KeyField field{provider};
    field.hadKey = !existing.IsEmpty();
    field.ctrl = new wxTextCtrl(page, wxID_ANY, existing,
                                wxDefaultPosition, FromDIP(wxSize(380, -1)),
                                wxTE_PASSWORD);
    field.show = new wxCheckBox(page, wxID_ANY, "Show");
    keyRow->Add(field.ctrl, 1, wxALIGN_CENTER_VERTICAL);
    keyRow->Add(field.show, 0, wxALIGN_CENTER_VERTICAL | wxLEFT, 8);
    sizer->Add(keyRow, 0, wxEXPAND | wxLEFT | wxRIGHT | wxTOP, kMargin);
    keyFields_.push_back(field);

    if (linkLabel.IsEmpty()) return;
    auto* link = new wxHyperlinkCtrl(page, wxID_ANY, linkLabel, linkUrl);
    sizer->Add(link, 0, wxLEFT | wxRIGHT | wxTOP, kMargin);
}

SettingsDialog::~SettingsDialog() {
    // A lookup still running must not call back into a dead dialog. Any
    // callback it already queued is dropped along with this window's events.
    std::lock_guard<std::mutex> lk(probe_->mu);
    probe_->target = nullptr;
}

void SettingsDialog::StartClaudeProbe() {
    // `claude --version` usually takes milliseconds but can take seconds
    // (macOS checks a freshly updated binary on its first run), so it never
    // runs on the GUI thread. Detached: the dialog may close before it ends.
    std::thread([probe = probe_]() {
        const std::string exe = FindClaudeExecutable();
        const std::string version = ClaudeVersion(exe);
        std::lock_guard<std::mutex> lk(probe->mu);
        if (SettingsDialog* dlg = probe->target) {
            dlg->CallAfter([dlg, exe, version]() {
                dlg->OnClaudeProbed(exe, version);
            });
        }
    }).detach();
}

void SettingsDialog::OnClaudeProbed(const std::string& exe,
                                    const std::string& version) {
    if (exe.empty()) {
        claudeStatus_->Hide();
        claudeInstallLink_->Show();
        claudeStatus_->GetParent()->Layout();
        return;
    }
    wxString where = wxString::FromUTF8(exe);
    if (const char* home = std::getenv("HOME")) {
        wxString h = wxString::FromUTF8(home);
        if (!h.IsEmpty() && where.StartsWith(h)) where = "~" + where.Mid(h.length());
    }
    // `claude --version` prints e.g. "2.1.281 (Claude Code)".
    const std::string v = version.substr(0, version.find(' '));
    claudeStatus_->SetLabel(v.empty()
        ? "Found Claude Code at " + where
        : "Found Claude Code " + wxString::FromUTF8(v) + " at " + where);
    claudeStatus_->GetParent()->Layout();
}

void SettingsDialog::CheckLocalServer() {
    const int check = ++localCheck_;  // an earlier one still running is ignored
    const std::string server = NormalizeLocalServer(localServer_->GetValue().utf8_string());
    if (server.empty()) {
        localStatus_->SetLabel("Enter the address of your server first.");
        return;
    }
    wxString key;
    for (const KeyField& f : keyFields_)
        if (f.provider == Preferences::Provider::Local) key = f.ctrl->GetValue();
    key.Trim().Trim(false);
    localStatus_->SetLabel(wxString::FromUTF8("Looking for models\xE2\x80\xA6"));
    std::thread([probe = probe_, server, key = key.utf8_string(), check] {
        LocalModelsResult result = FetchLocalModels(server, key);
        std::lock_guard<std::mutex> lk(probe->mu);
        if (SettingsDialog* dlg = probe->target) {
            dlg->CallAfter([dlg, check, result = std::move(result)] {
                if (check == dlg->localCheck_) dlg->OnLocalServerChecked(result);
            });
        }
    }).detach();
}

void SettingsDialog::OnLocalServerChecked(const LocalModelsResult& result) {
    wxString text;
    if (!result.error.empty()) {
        text = wxString::FromUTF8(result.error);
    } else {
        const size_t n = result.models.size();
        text = n == 1 ? wxString("Found 1 model: ") : wxString::Format("Found %zu models: ", n);
        for (size_t i = 0; i < n; ++i)
            text += (i ? ", " : "") + wxString::FromUTF8(LocalModelName(result.models[i].id));
    }
    localStatus_->SetLabel(text);
    localStatus_->SetToolTip(text);
}

void SettingsDialog::ToggleShow(KeyField& field) {
    // wx 3.2 doesn't have a runtime toggle for wxTE_PASSWORD; recreate the
    // control with the new style and copy the value across.
    wxString cur = field.ctrl->GetValue();
    long style = wxTE_PROCESS_ENTER;
    if (!field.show->IsChecked()) style |= wxTE_PASSWORD;

    auto* sizer = field.ctrl->GetContainingSizer();
    auto* newCtrl = new wxTextCtrl(field.ctrl->GetParent(), wxID_ANY, cur,
                                   wxDefaultPosition, field.ctrl->GetSize(),
                                   style);
    // Keep the tab order: the field comes before its Show toggle.
    newCtrl->MoveBeforeInTabOrder(field.show);
    sizer->Replace(field.ctrl, newCtrl);
    field.ctrl->Destroy();
    field.ctrl = newCtrl;
    newCtrl->GetParent()->Layout();
}

void SettingsDialog::OnSave(wxCommandEvent& evt) {
    // What to store: every provider's key, except one that was empty and
    // still is, so a provider the user doesn't use never touches the keyring.
    struct Change {
        Preferences::Provider provider;
        wxString key;
    };
    std::vector<Change> changes;
    bool anyKey = false;
    for (const KeyField& field : keyFields_) {
        wxString key = field.ctrl->GetValue();
        key.Trim().Trim(false);
        if (key.IsEmpty() && !field.hadKey) continue;
        anyKey = anyKey || !key.IsEmpty();
        changes.push_back({field.provider, key});
    }

    if (keyringWasBroken_ && anyKey) {
        // The keyring daemon is in the known broken-first-launch state.
        // Warn the user and offer to store in plaintext instead.
        int answer = wxMessageBox(
            "The system keyring (gnome-keyring) is not fully initialized.\n\n"
            "This is a known issue on some Debian-based systems after a fresh "
            "install -\n"
            "the first login doesn't unlock the keyring, and the unlock "
            "prompt never appears.\n\n"
            "A system reboot fixes it, but until then API keys cannot "
            "be stored\n"
            "in the keyring.\n\n"
            "Store them in gritcode's settings file as plaintext instead?\n"
            "(~/.gritcode/gritcode.conf)\n\n"
            "Alternatively, cancel and reboot your system to clear the issue "
            "at\n"
            "the source - after a reboot the keyring will work normally.",
            "Keyring not available",
            wxYES_NO | wxICON_WARNING, this);
        if (answer != wxYES) return;  // keep dialog open
    }

    for (const Change& c : changes) {
        if (keyringWasBroken_ && !c.key.IsEmpty()) {
            // User accepted the plaintext fallback.
            if (!Preferences::SetApiKeyPlaintext(c.provider, c.key)) {
                wxMessageBox(
                    "Could not write the API key to the settings file.",
                    "gritcode", wxOK | wxICON_ERROR, this);
                return;
            }
            // Update the hint to reflect where the keys are now stored.
            hint_->SetLabel("Stored in application settings (plaintext).");
            continue;
        }
        // Normal path: store in the OS keyring.
        if (!Preferences::SetApiKey(c.provider, c.key)) {
            if (c.key.IsEmpty()) {
                // Deleting the key - also clear any plaintext copy so
                // HasApiKey is consistent.
                Preferences::SetApiKeyPlaintext(c.provider, wxString());
            }
            wxMessageBox(
                "Could not save the API key to the system keyring.\n\n"
                "If you're running headless or without a keyring daemon, the "
                "secret store may be unavailable.",
                "gritcode", wxOK | wxICON_ERROR, this);
            return;  // keep dialog open
        }
        // Also clear any stale plaintext copy so the keyring is the
        // single source of truth.
        Preferences::SetApiKeyPlaintext(c.provider, wxString());
    }

    // The other settings.
    Preferences::SetLocalServer(NormalizeLocalServer(localServer_->GetValue().utf8_string()));
    Preferences::SetLocalContextLimit(
        kContextLimits[std::max(0, localLimitChoice_->GetSelection())].tokens);
    Preferences::SetEnableGritHistory(gritHistoryCb_->IsChecked());
    Preferences::SetMistralEuEndpoint(mistralEuCb_->IsChecked());
    Preferences::SetReasoningEffort(
        effortChoice_->GetSelection() == 1 ? "max" : "high");
    int ce = claudeEffortChoice_->GetSelection();
    if (ce >= 0 && ce < (int)(sizeof(kClaudeEfforts) / sizeof(kClaudeEfforts[0])))
        Preferences::SetClaudeEffort(kClaudeEfforts[ce].value);

    evt.Skip();  // let default handler close with wxID_OK
}
