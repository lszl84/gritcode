#pragma once
#include <wx/dialog.h>
#include <wx/textctrl.h>
#include <wx/checkbox.h>
#include <wx/choice.h>
#include <wx/stattext.h>
#include "preferences.h"
#include <memory>
#include <string>
#include <vector>

class wxHyperlinkCtrl;
struct ClaudeProbeState;

// Modal dialog for editing API keys. Reads the current DeepSeek and Mistral
// keys from wxSecretStore (falling back to the plaintext config file if the
// system keyring is unavailable) on construction; on Save it writes back
// through Preferences. Cancel discards. Each key field is masked by default
// with a "Show" toggle.
//
// When the system keyring is in the known broken-first-launch state
// (Debian/XFCE/lightdm — default collection path reported but the object
// doesn't exist), the dialog warns the user and offers to store the keys
// in the application's plaintext settings file instead.
//
// Returns wxID_OK if the user saved (key may have changed) or wxID_CANCEL.
class SettingsDialog : public wxDialog {
public:
    SettingsDialog(wxWindow* parent);
    ~SettingsDialog() override;

private:
    // One provider's API key row.
    struct KeyField {
        Preferences::Provider provider;
        wxTextCtrl* ctrl = nullptr;
        wxCheckBox* show = nullptr;
        bool hadKey = false;  // a key was stored when the dialog opened
    };
    std::vector<KeyField> keyFields_;
    wxCheckBox*   mistralEuCb_   = nullptr;
    wxCheckBox*   gritHistoryCb_ = nullptr;
    wxChoice*     effortChoice_  = nullptr;
    wxChoice*     claudeEffortChoice_ = nullptr;
    wxStaticText* claudeStatus_ = nullptr;
    wxHyperlinkCtrl* claudeInstallLink_ = nullptr;
    // Shared with the background Claude Code lookup (see StartClaudeProbe).
    std::shared_ptr<ClaudeProbeState> claudeProbe_;
    wxStaticText* hint_    = nullptr;

    bool keyringWasBroken_ = false;  // snapshot at dialog-open time

    // Adds a provider's "API key:" label, masked field with its Show toggle
    // and the link to where a key is made.
    void AddKeyField(wxSizer* outer, Preferences::Provider provider,
                     const wxString& linkLabel, const wxString& linkUrl);
    void OnSave(wxCommandEvent&);
    void ToggleShow(KeyField& field);
    // Look up the claude executable and its version off the GUI thread, then
    // fill in claudeStatus_ (or show the install link) via OnClaudeProbed.
    void StartClaudeProbe();
    void OnClaudeProbed(const std::string& exe, const std::string& version);
};
