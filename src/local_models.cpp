#include "local_models.h"
#include "model_images.h"
#include "streaming_web_request.h"
#include <algorithm>
#include <array>
#include <cctype>

namespace {

using nlohmann::json;

constexpr std::string_view kRecordPrefix = "local/";

std::string StringOf(const json& obj, const char* key) {
    if (!obj.is_object()) return std::string();
    const auto it = obj.find(key);
    return it != obj.end() && it->is_string() ? it->get<std::string>() : std::string();
}

int IntOf(const json& obj, const char* key) {
    if (!obj.is_object()) return 0;
    const auto it = obj.find(key);
    if (it == obj.end() || !it->is_number_integer()) return 0;
    const auto v = it->get<long long>();
    return v > 0 ? (int)std::min<long long>(v, 100'000'000) : 0;
}

std::string Lower(std::string s) {
    std::ranges::transform(s, s.begin(), [](unsigned char c) { return (char)std::tolower(c); });
    return s;
}

// The context window, under the names the servers use for it. llama.cpp's
// n_ctx is what it runs with; its n_ctx_train is only what the model could
// do, so that one isn't used.
int WindowOf(const json& m) {
    for (const char* key : {"max_model_len", "max_context_length", "context_length",
                            "context_window"})
        if (int v = IntOf(m, key)) return v;
    if (const auto meta = m.find("meta"); meta != m.end()) return IntOf(*meta, "n_ctx");
    return 0;
}

// Cuts `s` to at most `max` bytes without splitting a UTF-8 character.
std::string Shortened(const std::string& s, size_t max) {
    if (s.size() <= max) return s;
    size_t end = max;
    while (end > 0 && ((unsigned char)s[end] & 0xC0) == 0x80) --end;
    return s.substr(0, end) + "\n...[truncated]";
}

void ShortenStrings(json& v, size_t max) {
    if (v.is_string()) {
        if (v.get_ref<const std::string&>().size() > max)
            v = Shortened(v.get<std::string>(), max);
    } else if (v.is_structured()) {
        for (auto& child : v) ShortenStrings(child, max);
    }
}

std::string WireArguments(const std::string& args, size_t max) {
    json parsed = json::parse(args, nullptr, /*allow_exceptions=*/false);
    if (!parsed.is_object()) {
        // What the model wrote wasn't valid; its tool result says so.
        parsed = json::object();
        if (!args.empty()) parsed["invalid_arguments"] = args;
    }
    ShortenStrings(parsed, max);
    return parsed.dump(-1, ' ', false, json::error_handler_t::replace);
}

const json* ArrayOf(const json& obj, const char* key) {
    if (!obj.is_object()) return nullptr;
    const auto it = obj.find(key);
    return it != obj.end() && it->is_array() ? &*it : nullptr;
}

}  // namespace

std::string NormalizeLocalServer(std::string_view typed) {
    const char* ws = " \t\r\n";
    const size_t first = typed.find_first_not_of(ws);
    if (first == std::string_view::npos) return std::string();
    std::string url(typed.substr(first, typed.find_last_not_of(ws) - first + 1));

    if (url.find("://") == std::string::npos) url = "http://" + url;
    const size_t hostStart = url.find("://") + 3;
    auto dropSlashes = [&] {
        while (url.size() > hostStart && url.back() == '/') url.pop_back();
    };
    dropSlashes();
    for (std::string_view endpoint : {"/chat/completions", "/models"}) {
        if (url.size() > hostStart + endpoint.size() && url.ends_with(endpoint)) {
            url.resize(url.size() - endpoint.size());
            dropSlashes();
            break;
        }
    }
    if (url.size() == hostStart) return std::string();  // no host
    if (url.find('/', hostStart) == std::string::npos) url += "/v1";
    return url;
}

std::vector<LocalModel> ParseLocalModels(const std::string& body) {
    std::vector<LocalModel> out;
    const json j = json::parse(body, nullptr, /*allow_exceptions=*/false);
    if (!j.is_object()) return out;
    const auto data = j.find("data");
    if (data == j.end() || !data->is_array()) return out;
    for (const auto& m : *data) {
        LocalModel model;
        model.id = StringOf(m, "id");
        if (model.id.empty()) continue;
        // oMLX: "llm", "vlm", "audio_tts", ... Others don't say.
        const std::string type = StringOf(m, "model_type");
        if (!type.empty() && type != "llm" && type != "vlm") continue;
        const std::string name = Lower(model.id);
        if (std::ranges::any_of(std::array{"embed", "rerank", "tokenizer"}, [&](const char* w) {
                return name.find(w) != std::string::npos;
            }))
            continue;
        model.contextWindow = WindowOf(m);
        if (!type.empty())
            model.vision = type == "vlm" ? LocalModel::Vision::Yes : LocalModel::Vision::No;
        out.push_back(std::move(model));
    }
    return out;
}

void AddLoadedWindows(std::vector<LocalModel>& models, const std::string& body) {
    const json j = json::parse(body, nullptr, /*allow_exceptions=*/false);
    const json* entries = ArrayOf(j, "models");
    if (!entries) return;
    auto set = [&models](const std::string& id, int window) {
        if (id.empty() || window <= 0) return;
        for (LocalModel& m : models)
            if (m.id == id && (m.contextWindow <= 0 || window < m.contextWindow))
                m.contextWindow = window;
    };
    for (const json& e : *entries) {
        // Ollama's running models.
        set(StringOf(e, "model"), IntOf(e, "context_length"));
        // LM Studio's models, each with the copies of it that are loaded.
        // Their max_context_length is only what the model could do.
        if (const json* loaded = ArrayOf(e, "loaded_instances")) {
            for (const json& copy : *loaded) {
                if (!copy.is_object() || !copy.contains("config")) continue;
                const int window = IntOf(copy["config"], "context_length");
                const std::string key = StringOf(e, "key"), id = StringOf(copy, "id");
                set(key, window);
                if (id != key) set(id, window);
            }
        }
    }
}

LocalModelsResult FetchLocalModels(const std::string& baseUrl, const std::string& apiKey,
                                   WebCancelToken* token) {
    auto get = [&](const std::string& url) {
        WebRequestSpec spec;
        spec.url = url;
        spec.connectTimeoutSeconds = 3;
        spec.idleTimeoutSeconds = 5;
        spec.headers.push_back({"Accept", "application/json"});
        if (!apiKey.empty()) spec.headers.push_back({"Authorization", "Bearer " + apiKey});
        return RequestSync(std::move(spec), token);
    };
    const WebResponse resp = get(baseUrl + "/models");

    LocalModelsResult result;
    if (resp.status == 401 || resp.status == 403) {
        result.error = apiKey.empty() ? "The server asks for an API key"
                                      : "The server refused the API key";
    } else if (!resp.ok) {
        result.error = "No model list at " + baseUrl + " (" + resp.error + ")";
    } else {
        result.models = ParseLocalModels(resp.body);
        if (result.models.empty())
            result.error = "The server at " + baseUrl + " lists no chat models";
        // LM Studio and Ollama leave the context window out of that list, and
        // tell it in their own API once a model is loaded.
        const std::string root = baseUrl.substr(0, baseUrl.find('/', baseUrl.find("://") + 3));
        for (const char* path : {"/api/v1/models", "/api/ps"}) {
            if (std::ranges::none_of(result.models,
                                     [](const LocalModel& m) { return m.contextWindow <= 0; }))
                break;
            if (const WebResponse r = get(root + path); r.ok)
                AddLoadedWindows(result.models, r.body);
        }
    }
    return result;
}

void MergeLocalModels(std::vector<LocalModel>& known, std::vector<LocalModel> latest) {
    for (LocalModel& m : known) m.listed = false;
    for (LocalModel& m : latest) {
        const auto it = std::ranges::find(known, m.id, &LocalModel::id);
        if (it != known.end()) *it = std::move(m);
        else known.push_back(std::move(m));
    }
}

std::string LocalModelName(const std::string& id) {
    std::string name = id;
    if (const size_t slash = name.rfind('/'); slash != std::string::npos && slash + 1 < name.size())
        name = name.substr(slash + 1);
    if (const size_t org = name.find("--"); org != std::string::npos && org + 2 < name.size())
        name = name.substr(org + 2);
    return name;
}

std::string LocalRecordId(const std::string& id) {
    return std::string(kRecordPrefix) + id;
}

bool IsLocalRecordId(const std::string& recorded) {
    return recorded.starts_with(kRecordPrefix);
}

std::string LocalIdFromRecord(const std::string& recorded) {
    return IsLocalRecordId(recorded) ? recorded.substr(kRecordPrefix.size()) : recorded;
}

nlohmann::json LocalWireMessages(const nlohmann::json& messages, size_t maxArgChars,
                                 bool imagesInToolResults) {
    json out = json::array();
    json waiting = json::array();  // image parts for a user message after the tool results
    if (!messages.is_array()) return out;
    for (const auto& m : messages) {
        if (!m.is_object()) continue;
        const std::string role = StringOf(m, "role");
        json w = {{"role", role}, {"content", StringOf(m, "content")}};
        json parts = json::array();
        if (const auto images = m.find("images"); images != m.end() && images->is_array())
            for (const auto& image : *images)
                if (json part = ImagePart(image); !part.is_null()) parts.push_back(std::move(part));
        if (role == "tool" && !imagesInToolResults) {
            for (auto& part : parts) waiting.push_back(std::move(part));
            parts.clear();
        } else if (!waiting.empty()) {
            // Two user messages in a row are refused by some chat templates.
            if (role == "user") parts.insert(parts.end(), waiting.begin(), waiting.end());
            else out.push_back({{"role", "user"}, {"content", std::move(waiting)}});
            waiting = json::array();
        }
        if (!parts.empty()) {
            const json text = {{"type", "text"}, {"text", w["content"]}};
            parts.insert(parts.begin(), text);
            w["content"] = std::move(parts);
        }
        for (const char* key : {"reasoning_content", "tool_call_id", "name"})
            if (std::string v = StringOf(m, key); !v.empty()) w[key] = std::move(v);
        if (const auto calls = m.find("tool_calls");
            calls != m.end() && calls->is_array() && !calls->empty()) {
            json wireCalls = json::array();
            for (const auto& tc : *calls) {
                const json fn = tc.is_object() ? tc.value("function", json::object())
                                               : json::object();
                wireCalls.push_back({
                    {"id", StringOf(tc, "id")},
                    {"type", "function"},
                    {"function",
                     {{"name", StringOf(fn, "name")},
                      {"arguments", WireArguments(StringOf(fn, "arguments"), maxArgChars)}}},
                });
            }
            w["tool_calls"] = std::move(wireCalls);
        }
        out.push_back(std::move(w));
    }
    if (!waiting.empty()) out.push_back({{"role", "user"}, {"content", std::move(waiting)}});
    return out;
}

bool IsOutOfMemoryError(int status, std::string error) {
    if (status == 507) return true;  // oMLX: the model doesn't fit right now
    std::ranges::transform(error, error.begin(),
                           [](unsigned char c) { return (char)std::tolower(c); });
    // oMLX, MLX and vLLM; then Ollama; then LM Studio.
    constexpr std::array kPhrases = {
        "prefill_memory_", "memory guard", "memory ceiling", "memory limit", "memory pressure",
        "out of memory", "outofmemory", "insufficient memory", "not enough memory",
        "more system memory", "insufficient system resources"};
    return std::ranges::any_of(kPhrases, [&](const char* phrase) {
        return error.find(phrase) != std::string::npos;
    });
}
