#pragma once

#include <functional>
#include <memory>
#include <string>

class wxTaskBarIcon;

// Starts a second, independent gritcode on a new thread in `cwd`. macOS
// launches it, so it is not our child: either one can quit or crash without
// the other. A failure to launch is shown to the user.
void LaunchNewInstance(const std::string& cwd);

// Adds "New Window" to the app's Dock menu for as long as the result lives.
std::unique_ptr<wxTaskBarIcon> MakeDockMenu(std::function<void()> onNewWindow);
