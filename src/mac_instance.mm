#import <AppKit/AppKit.h>
#include <wx/wx.h>
#include <wx/taskbar.h>
#include "mac_instance.h"

namespace {

class DockMenu : public wxTaskBarIcon {
public:
    explicit DockMenu(std::function<void()> onNewWindow)
        : wxTaskBarIcon(wxTBI_DOCK) {
        Bind(wxEVT_MENU, [f = std::move(onNewWindow)](wxCommandEvent&) { f(); }, wxID_NEW);
    }

protected:
    wxMenu* CreatePopupMenu() override {
        auto* menu = new wxMenu;
        menu->Append(wxID_NEW, "New Window");
        return menu;
    }
};

}  // namespace

void LaunchNewInstance(const std::string& cwd) {
    @autoreleasepool {
        NSWorkspaceOpenConfiguration* config = [NSWorkspaceOpenConfiguration configuration];
        config.createsNewApplicationInstance = YES;
        config.arguments = @[ [@"--new-thread=" stringByAppendingString:@(cwd.c_str())] ];
        // Otherwise it would not get ours: started from a terminal with, say,
        // another XDG_DATA_HOME, it would open other threads.
        config.environment = NSProcessInfo.processInfo.environment;
        [NSWorkspace.sharedWorkspace
            openApplicationAtURL:NSBundle.mainBundle.bundleURL
                   configuration:config
               completionHandler:^(NSRunningApplication*, NSError* error) {
            if (!error) return;
            const wxString why = wxString::FromUTF8(error.localizedDescription.UTF8String);
            dispatch_async(dispatch_get_main_queue(), ^{
                wxMessageBox("Couldn't open a new window: " + why, "gritcode",
                             wxOK | wxICON_ERROR);
            });
        }];
    }
}

std::unique_ptr<wxTaskBarIcon> MakeDockMenu(std::function<void()> onNewWindow) {
    return std::make_unique<DockMenu>(std::move(onNewWindow));
}
