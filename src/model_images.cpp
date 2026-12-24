#include "model_images.h"
#include "image_store.h"

#include <wx/image.h>
#include <wx/log.h>
#include <wx/mstream.h>

#include <algorithm>
#include <deque>
#include <filesystem>
#include <fstream>
#include <map>
#include <mutex>
#include <sstream>
#include <string_view>
#include <vector>

namespace {

namespace fs = std::filesystem;
using nlohmann::json;

// Past this many images, or this share of the window, old ones go until
// kKeepImages or half the share is left.
constexpr size_t kMaxImages  = 8;
constexpr size_t kKeepImages = 4;
constexpr int kImagesWindowShare = 4;
// Images that arrive together are shown together, up to this share.
constexpr int kNewImagesWindowShare = 2;
// Larger ones are sent scaled down to this: text in a full-screen Retina
// screenshot stays readable at a third of the tokens.
constexpr int kMaxEdge = 2048;
constexpr int kUnknownImageTokens = 3000;
constexpr size_t kMaxFileBytes = 32u * 1024u * 1024u;

std::string Str(const json& obj, const char* key) {
    if (!obj.is_object()) return {};
    const auto it = obj.find(key);
    return it != obj.end() && it->is_string() ? it->get<std::string>() : std::string();
}

std::string ReadFile(const std::string& path) {
    std::ifstream f(path, std::ios::binary);
    std::ostringstream ss;
    if (f) ss << f.rdbuf();
    return ss.str();
}

std::string Base64(const std::string& data) {
    static constexpr char tbl[] =
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string out;
    out.reserve((data.size() + 2) / 3 * 4);
    for (size_t i = 0; i < data.size(); i += 3) {
        unsigned n = (unsigned char)data[i] << 16;
        if (i + 1 < data.size()) n |= (unsigned char)data[i + 1] << 8;
        if (i + 2 < data.size()) n |= (unsigned char)data[i + 2];
        out += tbl[n >> 18];
        out += tbl[(n >> 12) & 63];
        out += i + 1 < data.size() ? tbl[(n >> 6) & 63] : '=';
        out += i + 2 < data.size() ? tbl[n & 63] : '=';
    }
    return out;
}

// An image as sent: the stored file, or a smaller copy beside it.
struct Sendable {
    std::string path;  // empty: the image is gone
    std::string mime;
    int width = 0;     // 0: not known (a format wx can't read)
    int height = 0;

    int Tokens() const {
        // Vision models take one token per 28x28 pixels or a little less.
        return width > 0 ? width * height / 784 + 16 : kUnknownImageTokens;
    }
};

Sendable MakeSendable(const std::string& hash, const std::string& mime) {
    Sendable s{ImageStore::PathFor(hash, mime), mime};
    if (s.path.empty()) return s;
    wxLogNull quiet;
    const std::string bytes = ReadFile(s.path);
    wxMemoryInputStream in(bytes.data(), bytes.size());
    wxImage img;
    if (!img.LoadFile(in)) return s;
    s.width = img.GetWidth();
    s.height = img.GetHeight();
    const int edge = std::max(s.width, s.height);
    if (edge <= kMaxEdge) return s;

    const bool jpeg = mime == "image/jpeg";
    const std::string small = ImageStore::Dir() + "/" + hash + "-" + std::to_string(kMaxEdge)
                              + (jpeg ? ".jpg" : ".png");
    const int w = std::max(1, (int)((long long)s.width * kMaxEdge / edge));
    const int h = std::max(1, (int)((long long)s.height * kMaxEdge / edge));
    std::error_code ec;
    if (!fs::exists(small, ec)) {
        img.Rescale(w, h, wxIMAGE_QUALITY_HIGH);
        if (jpeg) img.SetOption(wxIMAGE_OPTION_QUALITY, 90);
        wxMemoryOutputStream out;
        if (!img.SaveFile(out, jpeg ? wxBITMAP_TYPE_JPEG : wxBITMAP_TYPE_PNG)) return s;
        std::string data(out.GetSize(), '\0');
        out.CopyTo(data.data(), data.size());
        // Renamed into place: another window may be reading or writing it.
        const std::string tmp = small + "." + ImageStore::Hash(std::to_string((size_t)&img))
                                + ".tmp";
        std::ofstream f(tmp, std::ios::binary);
        f.write(data.data(), (std::streamsize)data.size());
        f.close();
        if (f) fs::rename(tmp, small, ec);
        if (!f || ec) {
            fs::remove(tmp, ec);
            return s;
        }
    }
    return {small, jpeg ? "image/jpeg" : "image/png", w, h};
}

// Reading and scaling an image takes a moment, so once per run.
Sendable SendableFor(const json& image) {
    static std::mutex mutex;
    static std::map<std::string, Sendable> known;
    const std::string hash = Str(image, "sha256");
    std::string mime = Str(image, "mime");
    if (mime.empty()) mime = "image/png";
    {
        std::lock_guard lock(mutex);
        if (auto it = known.find(hash + mime); it != known.end()) return it->second;
    }
    Sendable s = MakeSendable(hash, mime);
    if (s.path.empty()) return s;
    std::lock_guard lock(mutex);
    return known[hash + mime] = s;
}

// "  - PATH (name)" for the notes.
std::string Listed(const json& image) {
    std::string mime = Str(image, "mime");
    if (mime.empty()) mime = "image/png";
    const std::string path = ImageStore::PathFor(Str(image, "sha256"), mime);
    const std::string name = Str(image, "name");
    return "\n  - " + (path.empty() ? "[no longer stored]" : path)
           + (name.empty() ? "" : " (" + name + ")");
}

bool HasImages(const json& m) {
    if (!m.is_object()) return false;
    const auto it = m.find("images");
    return it != m.end() && it->is_array() && !it->empty();
}

void AddText(json& m, const std::string& text) {
    m["content"] = Str(m, "content") + text;
}

}  // namespace

std::string SniffImageMime(std::string_view b) {
    if (b.starts_with("\x89PNG\r\n\x1a\n")) return "image/png";
    if (b.starts_with("\xff\xd8\xff")) return "image/jpeg";
    if (b.starts_with("GIF87a") || b.starts_with("GIF89a")) return "image/gif";
    if (b.starts_with("RIFF") && b.substr(0, 12).ends_with("WEBP")) return "image/webp";
    return {};
}

int SelectInlineImages(json& messages, int contextWindow) {
    struct Ref {
        size_t message;
        size_t image;
        int tokens;
    };
    // Images that reach the model at the same time: one user message's, or
    // those of all results of one round of tool calls.
    struct Group {
        std::vector<Ref> refs;
        bool latestUser = false;
    };
    std::vector<Group> groups;
    std::vector<std::vector<bool>> keep(messages.size());
    size_t lastUser = messages.size();
    for (size_t i = 0; i < messages.size(); ++i)
        if (Str(messages[i], "role") == "user") lastUser = i;
    bool inTools = false;
    for (size_t i = 0; i < messages.size(); ++i) {
        const bool tool = Str(messages[i], "role") == "tool";
        if (!tool || !inTools) groups.emplace_back();
        inTools = tool;
        if (!HasImages(messages[i])) continue;
        groups.back().latestUser = i == lastUser;
        const json& images = messages[i]["images"];
        keep[i].assign(images.size(), false);
        for (size_t k = 0; k < images.size(); ++k) {
            const Sendable s = SendableFor(images[k]);
            if (!s.path.empty()) groups.back().refs.push_back({i, k, s.Tokens()});
        }
    }

    auto sum = [](const auto& refs) {
        int n = 0;
        for (const Ref& r : refs) n += r.tokens;
        return n;
    };
    // Replayed from the start each time, so the choice only depends on the
    // conversation, and adding to it mostly leaves the earlier part as it was.
    const int budget = contextWindow / kImagesWindowShare;
    std::deque<Ref> kept;
    int total = 0;
    for (Group& g : groups) {
        while (g.refs.size() > 1 && sum(g.refs) > contextWindow / kNewImagesWindowShare)
            g.refs.erase(g.refs.begin());
        if (g.refs.empty()) continue;
        if (g.latestUser) {
            for (const Ref& r : g.refs) keep[r.message][r.image] = true;
            total += sum(g.refs);
            continue;
        }
        const int added = sum(g.refs);
        if (kept.size() + g.refs.size() > kMaxImages || sum(kept) + added > budget) {
            while (!kept.empty() && (kept.size() + g.refs.size() > kKeepImages
                                     || sum(kept) + added > budget / 2))
                kept.pop_front();
        }
        kept.insert(kept.end(), g.refs.begin(), g.refs.end());
    }
    for (const Ref& r : kept) keep[r.message][r.image] = true;
    total += sum(kept);

    for (size_t i = 0; i < messages.size(); ++i) {
        json& m = messages[i];
        if (!HasImages(m)) continue;
        std::string shown, left;
        json send = json::array();
        for (size_t k = 0; k < m["images"].size(); ++k) {
            const json& image = m["images"][k];
            (keep[i][k] ? shown : left) += Listed(image);
            if (keep[i][k]) send.push_back(image);
        }
        if (!shown.empty())
            AddText(m, "\n\n[Images in this message, in order, and where they are stored:"
                       + shown + "]");
        if (!left.empty())
            AddText(m, "\n\n[Images left out here to save context. To see one, call "
                       "view_image with its path:" + left + "]");
        m["images"] = std::move(send);
    }
    return total;
}

void ImagesAsNotes(json& messages, ImageInput input) {
    for (json& m : messages) {
        if (!m.is_object() || !m.contains("images")) continue;
        if (HasImages(m)) {
            std::string list;
            for (const json& image : m["images"])
                if (image.is_object()) list += Listed(image);
            if (input == ImageInput::None) {
                AddText(m, "\n\n[Image(s) you can't see: this model takes only text. Say so if "
                           "they matter, rather than guess what they show. The user can pick a "
                           "model with vision. They are stored at:" + list + "]");
            } else if (Str(m, "role") == "user") {
                AddText(m, "\n\n[The user attached image(s). They are stored at these paths "
                           "and must be analyzed with the ask_vision tool:" + list
                           + "\nUse ask_vision on each path to see them.]");
            } else {
                AddText(m, "\n\n[The image isn't shown here. Use ask_vision on its path to see "
                           "it:" + list + "]");
            }
        }
        m.erase("images");
    }
}

json ImagePart(const json& image) {
    const Sendable s = SendableFor(image);
    const std::string bytes = s.path.empty() ? std::string() : ReadFile(s.path);
    if (bytes.empty()) return nullptr;
    return {{"type", "image_url"},
            {"image_url", {{"url", "data:" + s.mime + ";base64," + Base64(bytes)}}}};
}

std::string ViewImage(const std::string& path, json& images) {
    std::error_code ec;
    if (!fs::is_regular_file(path, ec)) return "Error: cannot open " + path;
    if (fs::file_size(path, ec) > kMaxFileBytes)
        return "Error: image too large (max 32 MiB): " + path;
    const std::string bytes = ReadFile(path);
    const std::string mime = SniffImageMime(bytes);
    if (mime.empty()) return "Error: not a png, jpg, gif or webp image: " + path;
    const std::string hash = ImageStore::Save(bytes, mime);
    if (hash.empty()) return "Error: couldn't store a copy of " + path;
    const json image = {{"sha256", hash}, {"mime", mime},
                        {"name", fs::path(path).filename().string()}};
    const Sendable s = SendableFor(image);
    // A server that can't read an image refuses the whole conversation.
    if (s.width == 0 && mime != "image/webp") return "Error: damaged image: " + path;
    images.push_back(image);
    std::string text = "Viewed " + path;
    if (s.width > 0)
        text += " (shown at " + std::to_string(s.width) + "x" + std::to_string(s.height) + ")";
    return text;
}
