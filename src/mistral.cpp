#include "mistral.h"
#include <algorithm>
#include <cctype>
#include <cstdint>
#include <cstdlib>
#include <map>
#include <string_view>

namespace {

using nlohmann::json;

std::string BaseUrl(bool eu) {
    // The override for both regions comes first: an instance pointed at a
    // fake must not reach the real EU endpoint because the setting is on.
    const char* env = eu ? std::getenv("GRIT_MISTRAL_EU_URL") : nullptr;
    if (!env || !*env) env = std::getenv("GRIT_MISTRAL_URL");
    std::string url = env && *env ? env
                      : eu ? "https://api.eu.mistral.ai/v1"
                           : "https://api.mistral.ai/v1";
    while (!url.empty() && url.back() == '/') url.pop_back();
    return url;
}

std::string StringOf(const json& obj, const char* key) {
    if (!obj.is_object()) return std::string();
    const auto it = obj.find(key);
    return it != obj.end() && it->is_string() ? it->get<std::string>() : std::string();
}

bool FlagOf(const json& obj, const char* key) {
    if (!obj.is_object()) return false;
    const auto it = obj.find(key);
    return it != obj.end() && it->is_boolean() && it->get<bool>();
}

int FallbackRank(const std::string& id) {
    const auto& fallback = MistralFallbackModels();
    const auto it = std::ranges::find(fallback, id, &MistralModel::id);
    return it == fallback.end() ? (int)fallback.size() : (int)(it - fallback.begin());
}

// Whether `a` names a group of aliases better than `b`: a fallback id first,
// then a "-latest" alias (it follows the model's upgrades and reads best),
// then the shortest id.
bool BetterName(const std::string& a, const std::string& b) {
    const int ra = FallbackRank(a), rb = FallbackRank(b);
    if (ra != rb) return ra < rb;
    const bool la = a.ends_with("-latest"), lb = b.ends_with("-latest");
    if (la != lb) return la;
    if (a.size() != b.size()) return a.size() < b.size();
    return a < b;
}

// Mistral's own tool call ids are 9 letters or digits, and the API has
// refused others. A turn that started on another provider has that
// provider's ids in its history, so those are mapped, always to the same id.
std::string WireToolCallId(const std::string& id) {
    const bool native = id.size() == 9 && std::ranges::all_of(id, [](unsigned char c) {
        return std::isalnum(c) != 0;
    });
    if (native) return id;
    uint64_t h = 1469598103934665603ull;  // FNV-1a
    for (unsigned char c : id) {
        h ^= c;
        h *= 1099511628211ull;
    }
    static constexpr std::string_view kAlphabet =
        "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz";
    std::string out(9, '0');
    for (char& c : out) {
        c = kAlphabet[h % kAlphabet.size()];
        h /= kAlphabet.size();
    }
    return out;
}

// The text of a chunk list's {"type": "text"} chunks.
std::string TextOfChunks(const json& chunks) {
    std::string out;
    if (!chunks.is_array()) return out;
    for (const auto& c : chunks)
        if (StringOf(c, "type") == "text") out += StringOf(c, "text");
    return out;
}

}  // namespace

const std::string& MistralChatUrl(bool eu) {
    static const std::string global = BaseUrl(false) + "/chat/completions";
    static const std::string regional = BaseUrl(true) + "/chat/completions";
    return eu ? regional : global;
}

const std::string& MistralModelsUrl(bool eu) {
    static const std::string global = BaseUrl(false) + "/models";
    static const std::string regional = BaseUrl(true) + "/models";
    return eu ? regional : global;
}

const std::vector<MistralModel>& MistralFallbackModels() {
    static const std::vector<MistralModel> models = {
        {"mistral-5-flash", 1'000'000},
        {"mistral-5-nano", 1'000'000},
        {"mistral-large-latest", 1'000'000},
    };
    return models;
}

bool IsMistralModelId(const std::string& id) {
    return id.starts_with("mistral-");
}

std::optional<std::vector<MistralModel>> MistralCatalogModels(const std::string& body) {
    const json j = json::parse(body, nullptr, /*allow_exceptions=*/false);
    const json* data = nullptr;
    if (j.is_array()) data = &j;
    else if (j.is_object() && j.contains("data") && j["data"].is_array()) data = &j["data"];
    if (!data) return std::nullopt;

    // One entry per group of aliases; the API lists each alias as a model of
    // its own, naming the others in `aliases`.
    std::map<std::string, MistralModel> groups;
    for (const auto& m : *data) {
        const std::string id = StringOf(m, "id");
        if (!IsMistralModelId(id)) continue;  // other families, fine-tunes
        const auto caps = m.find("capabilities");
        if (caps == m.end() || !FlagOf(*caps, "completion_chat")
            || !FlagOf(*caps, "function_calling"))
            continue;
        if (const std::string type = StringOf(m, "type"); !type.empty() && type != "base")
            continue;
        if (!StringOf(m, "deprecation").empty()) continue;

        std::vector<std::string> names = {id};
        if (const auto al = m.find("aliases"); al != m.end() && al->is_array())
            for (const auto& a : *al)
                if (a.is_string()) names.push_back(a.get<std::string>());
        std::ranges::sort(names);
        std::string key;
        for (const auto& n : names) key += n + "\n";

        int window = 0;
        if (const auto w = m.find("max_context_length"); w != m.end() && w->is_number_integer())
            window = w->get<int>();
        if (window <= 0) window = 128'000;  // not stated: assume a small one

        const auto [it, added] = groups.try_emplace(key, MistralModel{id, window});
        if (!added && BetterName(id, it->second.id)) it->second = {id, window};
    }
    if (groups.empty()) return std::nullopt;

    std::vector<MistralModel> out;
    for (auto& [key, model] : groups) out.push_back(std::move(model));
    std::ranges::sort(out, [](const MistralModel& a, const MistralModel& b) {
        const int ra = FallbackRank(a.id), rb = FallbackRank(b.id);
        return ra != rb ? ra < rb : a.id < b.id;
    });
    return out;
}

std::string MistralModelLabel(const std::string& id) {
    std::string_view rest = id;
    if (IsMistralModelId(id)) rest.remove_prefix(std::string_view("mistral-").size());
    std::string out = "Mistral";
    bool prevNumber = false;
    while (!rest.empty()) {
        const size_t dash = rest.find('-');
        std::string word(rest.substr(0, dash));
        rest = dash == std::string_view::npos ? std::string_view() : rest.substr(dash + 1);
        if (word.empty() || word == "latest") continue;
        const bool number = std::ranges::all_of(word, [](unsigned char c) {
            return std::isdigit(c) != 0;
        });
        // "4-0" is version 4.0.
        out += number && prevNumber ? "." : " ";
        word[0] = (char)std::toupper((unsigned char)word[0]);
        out += word;
        prevNumber = number;
    }
    return out;
}

ContentParts SplitContent(const nlohmann::json& content) {
    ContentParts parts;
    if (content.is_string()) {
        parts.text = content.get<std::string>();
        return parts;
    }
    if (!content.is_array()) return parts;
    for (const auto& chunk : content) {
        const std::string type = StringOf(chunk, "type");
        if (type == "text") {
            parts.text += StringOf(chunk, "text");
        } else if (type == "thinking") {
            // {"type": "thinking", "thinking": [{"type": "text", "text": ...}]}
            const auto th = chunk.find("thinking");
            if (th == chunk.end()) continue;
            parts.reasoning += th->is_string() ? th->get<std::string>() : TextOfChunks(*th);
        }
    }
    return parts;
}

nlohmann::json MistralWireMessages(const nlohmann::json& messages) {
    json out = json::array();
    if (!messages.is_array()) return out;
    for (const auto& m : messages) {
        if (!m.is_object()) continue;
        const std::string role = StringOf(m, "role");
        // A string, or the text of a chunk list: the API takes chunk lists
        // too, but not every chunk type on every role.
        std::string text;
        if (const auto c = m.find("content"); c != m.end()) text = SplitContent(*c).text;

        // The API refuses a user message right after tool results, where a turn
        // was cancelled or its next request failed.
        if (role == "user" && !out.empty() && StringOf(out.back(), "role") == "tool")
            out.push_back({{"role", "assistant"}, {"content", "(interrupted)"}});

        json w = {{"role", role}};
        if (role == "assistant") {
            const std::string reasoning = StringOf(m, "reasoning_content");
            if (reasoning.empty()) {
                w["content"] = text;
            } else {
                // Mistral asks for a turn's thinking back with the turn.
                json chunks = json::array({
                    {{"type", "thinking"},
                     {"thinking", json::array({{{"type", "text"}, {"text", reasoning}}})}},
                });
                if (!text.empty()) chunks.push_back({{"type", "text"}, {"text", text}});
                w["content"] = std::move(chunks);
            }
            if (const auto calls = m.find("tool_calls");
                calls != m.end() && calls->is_array() && !calls->empty()) {
                json wireCalls = json::array();
                for (const auto& tc : *calls) {
                    if (!tc.is_object()) continue;
                    const auto fn = tc.find("function");
                    const json none = json::object();
                    const json& f = fn != tc.end() ? *fn : none;
                    wireCalls.push_back({
                        {"id", WireToolCallId(StringOf(tc, "id"))},
                        {"type", "function"},
                        {"function",
                         {{"name", StringOf(f, "name")},
                          {"arguments", StringOf(f, "arguments")}}},
                    });
                }
                w["tool_calls"] = std::move(wireCalls);
            }
        } else if (role == "tool") {
            w["content"] = text;
            w["tool_call_id"] = WireToolCallId(StringOf(m, "tool_call_id"));
            if (const std::string name = StringOf(m, "name"); !name.empty()) w["name"] = name;
        } else {
            w["content"] = text;
        }
        out.push_back(std::move(w));
    }
    return out;
}

std::string MistralCacheKey(const std::string& threadId) {
    return "gritcode-" + threadId;
}

std::string MistralErrorMessage(const nlohmann::json& body) {
    if (!body.is_object()) return std::string();
    // {"object": "error", "message": "...", "type": "...", "code": "1300"}
    if (std::string msg = StringOf(body, "message"); !msg.empty()) {
        if (const std::string code = StringOf(body, "code"); !code.empty())
            msg += " (code " + code + ")";
        return msg;
    }
    const auto detail = body.find("detail");
    if (detail == body.end()) return std::string();
    // {"detail": "Invalid API Key"}
    if (detail->is_string()) return detail->get<std::string>();
    // {"detail": [{"loc": ["body", "messages", 2], "msg": "..."}]}
    std::string out;
    if (detail->is_array()) {
        for (const auto& d : *detail) {
            const std::string msg = StringOf(d, "msg");
            if (msg.empty()) continue;
            if (!out.empty()) out += "; ";
            out += msg;
            const auto loc = d.find("loc");
            if (loc == d.end() || !loc->is_array() || loc->empty()) continue;
            std::string where;
            for (const auto& part : *loc) {
                if (!where.empty()) where += ".";
                where += part.is_string() ? part.get<std::string>() : part.dump();
            }
            out += " (" + where + ")";
        }
    }
    return out;
}
