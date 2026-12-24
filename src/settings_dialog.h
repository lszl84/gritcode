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
class wxNotebook;
struct SettingsProbeState;
struct LocalModelsResult;

// Modal dialog for the settings, with a tab per model provider and one for the
// agent's tools. Reads the current DeepSeek and Mistral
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
    // The tabs, in order.
    enum class Page { DeepSeek, Mistral, Claude, Local, Tools };

    SettingsDialog(wxWindow* parent, Page page);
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
    wxNotebook*   book_          = nullptr;
    wxTextCtrl*   localServer_   = nullptr;
    wxStaticText* localStatus_   = nullptr;
    wxChoice*     localLimitChoice_ = nullptr;
    int           localCheck_    = 0;  // the latest CheckLocalServer
    wxCheckBox*   mistralEuCb_   = nullptr;
    wxCheckBox*   gritHistoryCb_ = nullptr;
    wxChoice*     effortChoice_  = nullptr;
    wxChoice*     claudeEffortChoice_ = nullptr;
    wxStaticText* claudeStatus_ = nullptr;
    wxHyperlinkCtrl* claudeInstallLink_ = nullptr;
    // Shared with the background lookups (StartClaudeProbe, CheckLocalServer).
    std::shared_ptr<SettingsProbeState> probe_;
    wxStaticText* hint_    = nullptr;

    bool keyringWasBroken_ = false;  // snapshot at dialog-open time

    // Adds a tab; its contents go in the sizer, with `page` as their parent.
    wxSizer* AddPage(wxWindow*& page, const wxString& title);
    // Adds a provider's key label, masked field with its Show toggle and, if
    // given, the link to where a key is made.
    void AddKeyField(wxWindow* page, wxSizer* sizer, Preferences::Provider provider,
                     const wxString& label, const wxString& linkLabel = {},
                     const wxString& linkUrl = {});
    void AddLocalPage();
    void OnSave(wxCommandEvent&);
    void ToggleShow(KeyField& field);
    // Look up the claude executable and its version off the GUI thread, then
    // fill in claudeStatus_ (or show the install link) via OnClaudeProbed.
    void StartClaudeProbe();
    void OnClaudeProbed(const std::string& exe, const std::string& version);
    // Ask the server typed in the Local tab for its models, off the GUI
    // thread, and say in localStatus_ what it answered.
    void CheckLocalServer();
    void OnLocalServerChecked(const LocalModelsResult& result);
};
