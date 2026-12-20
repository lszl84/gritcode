#pragma once
#include <cstdlib>
#include <string>

// DeepSeek's endpoints. GRIT_DEEPSEEK_URL replaces the base
// (https://api.deepseek.com): a test/dev hook like GRIT_MISTRAL_URL, for a
// local fake. The strings live as long as the program.
inline std::string DeepseekBaseUrl() {
    const char* env = std::getenv("GRIT_DEEPSEEK_URL");
    std::string url = env && *env ? env : "https://api.deepseek.com";
    while (!url.empty() && url.back() == '/') url.pop_back();
    return url;
}

inline const std::string& DeepseekChatUrl() {
    static const std::string url = DeepseekBaseUrl() + "/chat/completions";
    return url;
}

inline const std::string& DeepseekModelsUrl() {
    static const std::string url = DeepseekBaseUrl() + "/models";
    return url;
}
