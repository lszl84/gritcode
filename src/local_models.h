#pragma once
#include <nlohmann/json.hpp>
#include <string>
#include <string_view>
#include <vector>

struct WebCancelToken;

// Models on the user's own machine or network, behind an OpenAI-compatible
// server (oMLX, LM Studio, llama.cpp, Ollama, vLLM, ...). They differ from
// the hosted providers in these ways, handled here and where a route is
// `local`:
//  - which models exist, and in what order, changes with what the user loads,
//    so a model is remembered by its id and not by its place in the list;
//  - a thread on a local model stays on that server: no failure ever moves
//    it, its images or its subagents to a hosted one;
//  - the API key is optional, and the first token can take minutes.

struct LocalModel {
    std::string id;
    int contextWindow = 0;  // tokens; 0 when the server doesn't say
    // Whether it takes images; Unknown when the server doesn't say.
    enum class Vision { Unknown, Yes, No } vision = Vision::Unknown;
    // In the server's latest list. One that no longer is keeps its place, so
    // an index into the list names the same model for as long as the app runs.
    bool listed = true;
};

// The window assumed for a model whose server states none.
inline constexpr int kLocalDefaultContext = 32'768;

// The server's base URL from what the user typed: "localhost:8080" ->
// "http://localhost:8080/v1". A path is kept, except a pasted endpoint
// ("/chat/completions", "/models"). Empty stays empty.
std::string NormalizeLocalServer(std::string_view typed);

// The chat models of a GET /models response body. Speech, embedding
// and similar models are left out when the server or the name says so.
std::vector<LocalModel> ParseLocalModels(const std::string& body);

// Fills in the context windows of loaded models from the body of LM Studio's
// GET /api/v1/models or Ollama's GET /api/ps.
void AddLoadedWindows(std::vector<LocalModel>& models, const std::string& body);

struct LocalModelsResult {
    std::vector<LocalModel> models;
    std::string error;  // for the user; empty on success
};
// Asks the server at `baseUrl` for its models. Blocks for up to a few
// seconds. `apiKey` may be empty.
LocalModelsResult FetchLocalModels(const std::string& baseUrl, const std::string& apiKey,
                                   WebCancelToken* token = nullptr);

// Updates `known` with the server's latest list: see LocalModel::listed.
void MergeLocalModels(std::vector<LocalModel>& known, std::vector<LocalModel> latest);

// "mlx-community--Qwen3.5-9B-4bit" and "models/Qwen3.5-9B-4bit" ->
// "Qwen3.5-9B-4bit".
std::string LocalModelName(const std::string& id);

// A local model's id as recorded in a thread: "local/" and the id. A local
// "deepseek-r1" must not pass for one of DeepSeek's own models.
std::string LocalRecordId(const std::string& id);
bool IsLocalRecordId(const std::string& recorded);
std::string LocalIdFromRecord(const std::string& recorded);

// Whether an error (its HTTP status, 0 for one inside a reply's stream, and
// its text or JSON) says that the server had too little memory. That passes
// once other programs free some, unlike what is wrong with a request.
bool IsOutOfMemoryError(int status, std::string error);

// Request messages as local servers take them, from gritcode's own: only the
// standard fields, a `content` in every message, and tool call arguments that
// are always a JSON object, with strings over `maxArgChars` shortened.
// Servers parse the arguments for the chat template and refuse the whole
// request when one doesn't parse. A message's `images` (see model_images.h)
// become part of its content; with !imagesInToolResults those of tool results
// go into a user message after them.
nlohmann::json LocalWireMessages(const nlohmann::json& messages, size_t maxArgChars,
                                 bool imagesInToolResults = true);
