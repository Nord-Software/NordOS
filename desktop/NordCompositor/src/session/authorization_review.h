// SPDX-License-Identifier: BSD-3-Clause
#pragma once

#include <algorithm>
#include <cstddef>
#include <optional>
#include <set>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace nord::session {

struct AuthorizationDetails {
    std::string account;
    std::string operation;
    std::string application;
    std::string publisher;
    std::string version;
    bool preview = true;
    std::string summary;
    std::vector<std::string> entries;
};

struct AuthorizationRequest {
    AuthorizationDetails details;
    std::string response;
};

inline constexpr std::size_t kMaxAuthorizationPacket = 24576;
inline constexpr std::size_t kMaxReviewLibraries = 63;

// This parser has no access to credentials. The broker independently checks
// the peer, ancillary descriptors, current session and single-request state.
inline std::optional<AuthorizationRequest> decodeAuthorization(std::string_view packet, bool preview)
{
    if (packet.empty() || packet.size() > kMaxAuthorizationPacket)
        return std::nullopt;
    std::vector<std::string> f;
    for (;;) {
        if (f.size() >= 13 + 4 * kMaxReviewLibraries)
            return std::nullopt;
        const auto end = packet.find('\n');
        f.emplace_back(packet.substr(0, end));
        if (end == std::string_view::npos)
            break;
        packet.remove_prefix(end + 1);
    }

    const auto hex = [](const std::string &value, size_t size = 64) {
        return value.size() == size && value.find_first_not_of("0123456789abcdef") == std::string::npos;
    };
    const auto alnum = [](unsigned char c) {
        return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9');
    };
    const auto id = [&](const std::string &value, bool version = false) {
        return !value.empty() && value.size() <= 128 && alnum(value.front())
                && std::all_of(value.begin(), value.end(), [&](unsigned char c) {
                    return alnum(c) || c == '.' || c == '-' || c == '_' || (version && c == '+');
                });
    };
    const auto account = [&](const std::string &name) {
        if (name.empty() || name.size() > 64 || (name[0] >= '0' && name[0] <= '9')
            || (!alnum(name[0]) && name[0] != '_'))
            return false;
        return std::all_of(name.begin(), name.end(), [&](unsigned char c) {
            return alnum(c) || c == '.' || c == '-' || c == '_';
        });
    };
    const auto printable = [](const std::string &value, size_t limit) {
        return !value.empty() && value.size() <= limit
                && std::all_of(value.begin(), value.end(), [](unsigned char c) {
                    return c >= 32 && c <= 126;
                });
    };
    const bool extended = f[0] == (preview ? "NORD-AUTH-PREVIEW-3" : "NORD-AUTH-REQUEST-3");
    if (extended) {
        if (f.size() < 17 || (f.size() - 13) % 4 != 0)
            return std::nullopt;
    } else if (f.size() != (preview ? 6u : 8u)
               || f[0] != (preview ? "NORD-AUTH-PREVIEW-1" : "NORD-AUTH-REQUEST-2")) {
        return std::nullopt;
    }
    const bool demo = preview && !extended;
    if (!hex(f[1], demo ? 32 : 64) || !hex(f[2]) || !printable(f[3], 64)
        || (f[4] != "Install" && f[4] != "Publish"))
        return std::nullopt;
    if (demo) {
        if (!printable(f[5], 80))
            return std::nullopt;
    } else if (!account(f[3]) || !id(f[5]) || !id(f[6]) || !id(f[7], true)) {
        return std::nullopt;
    }

    AuthorizationRequest result;
    auto &details = result.details;
    details.account = f[3];
    details.operation = f[4];
    details.application = f[5];
    details.preview = preview;
    if (!demo) {
        details.publisher = f[6];
        details.version = f[7];
    }
    if (extended) {
        const bool install = f[4] == "Install";
        const auto action = [install](const std::string &kind) {
            return install ? (kind == "install" || kind == "reuse") : kind == "private";
        };
        const auto count = (f.size() - 13) / 4;
        if (!id(f[8]) || !hex(f[9]) || !action(f[10]) || !hex(f[11])
            || f[12] != std::to_string(count))
            return std::nullopt;

        std::set<std::pair<std::string, std::string>> names {{f[8], f[7]}};
        std::set<std::string> hashes {f[9]};
        const std::string root = !install ? "Publish" : f[10] == "reuse" ? "Reuse" : "Install";
        details.entries.push_back(root + " package   " + f[8] + "\nSHA-256   " + f[9]
                                  + (install ? "\nReceipt   " : "\nPublication   ") + f[11]);
        size_t reused = 0;
        for (size_t pos = 13; pos < f.size(); pos += 4) {
            const auto &kind = f[pos];
            const auto &name = f[pos + 1];
            const auto &version = f[pos + 2];
            const auto &hash = f[pos + 3];
            if (!action(kind) || !id(name) || !id(version, true) || !hex(hash)
                || !names.emplace(name, version).second || !hashes.insert(hash).second)
                return std::nullopt;
            reused += kind == "reuse";
            const std::string label = !install ? "Private" : kind == "reuse" ? "Reuse" : "Install";
            details.entries.push_back(label + "   " + name + "    Version   " + version
                                      + "\nSHA-256   " + hash);
        }
        details.summary = std::to_string(count) + (count == 1 ? " library" : " libraries");
        if (install)
            details.summary += "     " + std::to_string(count - reused)
                    + " new     " + std::to_string(reused) + " reused";
        else
            details.summary += "     Private to this application";
        result.response = preview ? "NORD-AUTH-PREVIEW-RESULT-3\n" : "NORD-AUTH-RESULT-3\n";
    } else {
        result.response = preview ? "NORD-AUTH-RESULT-1\n" : "NORD-AUTH-RESULT-2\n";
    }
    result.response += f[1] + "\n" + f[2] + "\n";
    if (!demo)
        result.response += f[4] + "\n";
    return result;
}

// All dimensions are logical pixels. Keep the shield visible around the
// dialog, including on the 640 x 480 mode used during a virtio display boot.
struct AuthorizationReviewLayout {
    int width;
    int height;

    static std::optional<AuthorizationReviewLayout> forOutput(int w, int h)
    {
        if (w < 632 || h < 472)
            return std::nullopt;
        return AuthorizationReviewLayout{std::min(736, w - 32), std::min(680, h - 32)};
    }

    // On a short display put the application identity at the beginning of
    // the measured pages. Keep the account and actions in fixed positions.
    bool compact(double info) const { return height - 306 - info < 160; }
    double navigationY(double info) const { return compact(info) ? 74. : 100. + info; }
    double rowsY(double info) const { return navigationY(info) + (compact(info) ? 44. : 50.); }
    double room(double info) const { return height - 156. - rowsY(info); }
    double summaryWidth() const { return width - 304.; }

    std::vector<std::string> rows(double info, const std::string &identity,
                                  const std::vector<std::string> &entries) const
    {
        if (!compact(info))
            return entries;
        std::vector<std::string> all;
        // Long identifiers may wrap to several lines. Keep each identifier
        // whole, even when the combined identity needs more than one page.
        size_t begin = 0;
        for (;;) {
            const auto end = identity.find('\n', begin);
            all.push_back(identity.substr(begin, end - begin));
            if (end == std::string::npos)
                break;
            begin = end + 1;
        }
        all.insert(all.end(), entries.begin(), entries.end());
        return all;
    }
};

// A row never splits across pages. Require a draw between forward steps,
// including the last step before a password may be submitted.
class AuthorizationPages
{
public:
    template<typename Fits>
    bool layout(const std::vector<std::string> &entries, Fits fits)
    {
        m_pages.clear();
        m_index = 0;
        m_painted = false;
        for (const auto &entry : entries) {
            if (entry.empty() || !fits(entry)) {
                m_pages.clear();
                return false;
            }
            if (!m_pages.empty()) {
                auto merged = m_pages.back() + "\n\n" + entry;
                if (fits(merged)) {
                    m_pages.back() = std::move(merged);
                    continue;
                }
            }
            m_pages.push_back(entry);
        }
        return !m_pages.empty();
    }

    bool move(bool forward)
    {
        if (!m_painted || (forward ? last() : m_index == 0))
            return false;
        m_index = forward ? m_index + 1 : m_index - 1;
        m_painted = false;
        return true;
    }

    void painted() const { m_painted = true; }
    bool ready() const { return !m_pages.empty() && last() && m_painted; }
    bool last() const { return m_index + 1 >= m_pages.size(); }
    size_t index() const { return m_index; }
    size_t count() const { return m_pages.size(); }
    const std::string &current() const { return m_pages.at(m_index); }

private:
    std::vector<std::string> m_pages;
    size_t m_index = 0;
    mutable bool m_painted = false;
};

} // namespace nord::session
