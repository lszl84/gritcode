#pragma once
#include <nlohmann/json.hpp>
#include <optional>
#include <string>
#include <vector>

// Mistral (api.mistral.ai). Its chat completions API is OpenAI-shaped, like
// DeepSeek's, with these differences, all handled here:
//  - a thinking model's `content` is a list of chunks rather than a string,
//    and the thinking goes back to the API the same way (there is no
//    `reasoning_content`);
//  - a request carrying a field the API doesn't know is refused (HTTP 422);
//  - a repeated prompt prefix is billed at the cached price only for requests
//    that carry a `prompt_cache_key`;
//  - tool call ids are 9 letters or digits;
//  - GET /models lists every alias of every kind of model;
//  - errors are {"message": ...} or {"detail": ...}, not {"error": {...}}.

struct MistralModel {
    std::string id;
    int contextWindow = 0;  // tokens, input and output together
};

// Endpoints. `eu` picks Mistral's EU endpoint (api.eu.mistral.ai), which runs
// inference in data centres in EU and EFTA countries, bills 10% more and
// serves only the models hosted there, over the global one (api.mistral.ai),
// which commits to no location. The strings live as long as the program.
//
// GRIT_MISTRAL_URL replaces the base (https://api.mistral.ai/v1) of both: a
// test/dev hook like GRIT_FREE_MODEL_URL, for a local fake. With
// GRIT_MISTRAL_EU_URL set as well, the EU endpoint has that base instead, so
// a test can tell where a request went.
const std::string& MistralChatUrl(bool eu);
const std::string& MistralModelsUrl(bool eu);

// The models offered when the catalog hasn't been fetched (no API key,
// network error, unreadable response). A fetched catalog lists these first
// and in this order, so a saved model index names the same model either way.
const std::vector<MistralModel>& MistralFallbackModels();

// The models to offer from a GET /models response body: chat models that can
// call tools, one per group of aliases, without the deprecated ones. Empty
// optional when the body can't be read or lists none, so the caller keeps
// what it had.
std::optional<std::vector<MistralModel>> MistralCatalogModels(const std::string& body);

// "mistral-5-flash" -> "Mistral 5 Flash", "mistral-large-latest" -> "Mistral
// Large", "mistral-large-4-0" -> "Mistral Large 4.0". UTF-8.
std::string MistralModelLabel(const std::string& id);

bool IsMistralModelId(const std::string& id);

// The model ask_vision sends images to when Mistral is the provider.
inline constexpr const char* kMistralVisionModel = "mistral-5-flash";

// The visible text and the reasoning of a message's or a streamed delta's
// `content`: a plain string (all text) from most providers, a list of
// {"type": "text"} and {"type": "thinking"} chunks from Mistral.
struct ContentParts {
    std::string text;
    std::string reasoning;
};
ContentParts SplitContent(const nlohmann::json& content);

// Request messages as Mistral takes them, from gritcode's own (OpenAI-shaped,
// with `reasoning_content` on assistant messages): only the fields the API
// knows, reasoning as a thinking chunk, tool call ids in Mistral's format.
nlohmann::json MistralWireMessages(const nlohmann::json& messages);

// The `prompt_cache_key` for the chat requests of thread `threadId`: the same
// on every request of a thread, which is what lets Mistral find the cached
// prefix. Mistral asks for no secrets in it; a thread id is a random number
// or a hash of the folder's path.
std::string MistralCacheKey(const std::string& threadId);

// The message of a Mistral error body, or empty when `body` isn't one.
std::string MistralErrorMessage(const nlohmann::json& body);
