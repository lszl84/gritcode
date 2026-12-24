#pragma once
#include <nlohmann/json.hpp>
#include <string>
#include <string_view>

// Images in a conversation, as its model gets them. A message in a thread
// lists its images in `images` ({sha256, mime, name}, see ImageStore): what
// the user attached, or on a view_image result what the agent looked at.

// How a model sees them.
enum class ImageInput {
    AskVision,         // as paths, with a tool that has a vision model describe one
    Inline,            // in the messages themselves
    InlineAfterTools,  // the same, for a server that takes none in tool results
    None,              // not at all: the model takes only text
};
inline bool IsInline(ImageInput i) {
    return i == ImageInput::Inline || i == ImageInput::InlineAfterTools;
}

// Readies `messages` (copies, for one request) for ImageInput::Inline: only
// the images to send stay in `images`, and the text says where all of them
// are stored. Each one costs context on every request, so the oldest are left
// out, several at a time: a server's prompt cache ends where the conversation
// changed, and with one out per image added it would hardly help again. What
// the latest user message has attached stays. Returns the estimated tokens of
// the images that are left.
int SelectInlineImages(nlohmann::json& messages, int contextWindow);

// The same for the other two ways: `images` gives way to a note in the text.
void ImagesAsNotes(nlohmann::json& messages, ImageInput input);

// The image as an image_url content part, or null when it is gone.
nlohmann::json ImagePart(const nlohmann::json& image);

// "image/png" and so on from a file's first bytes; empty when it is no png,
// jpg, gif or webp image.
std::string SniffImageMime(std::string_view bytes);

// The view_image tool: stores the image file and adds it to `images`. Returns
// the result's text, "Error: ..." for a file that is no usable image.
std::string ViewImage(const std::string& path, nlohmann::json& images);
