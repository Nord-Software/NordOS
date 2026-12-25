#include "core/dock_pins.h"
#include "core/system_client.h"

#include "base/paths.h"
#include "base/settings.h"

#include <algorithm>
#include <cstdlib>
#include <filesystem>
#include <utility>

namespace nord::shell {

namespace {

constexpr auto pinsKey = "PinnedApplications";

bool isAlphanumeric(char c)
{
    return (c >= 'a' && c <= 'z')
        || (c >= 'A' && c <= 'Z')
        || (c >= '0' && c <= '9');
}

} // namespace

DockPins::DockPins(std::string path)
    : m_path(std::move(path))
{
    base::Settings settings(m_path);

    const auto entries = settings.stringListValue(
        pinsKey, {"nord-write"});

    for (const auto& id : entries) {
        if (validIdentifier(id) && !contains(id))
            m_entries.push_back(id);
    }
}

DockPins::DockPins(SystemClient* client)
    : m_client(client), m_ready(client == nullptr)
{
    if (!m_client) {
        m_path = configurationPath();

        base::Settings settings(m_path);

        for (const auto& id : settings.stringListValue(
                 pinsKey, {"nord-write"})) {
            if (validIdentifier(id) && !contains(id))
                m_entries.push_back(id);
        }
    }
}

DockPins::~DockPins()
{
    m_lifetime.reset();
}

bool DockPins::refresh()
{
    if (!m_client)
        return true;

    if (m_pending)
        return false;

    m_pending = true;

    const bool submitted = m_client->readDockPins(
        [this, lifetime = std::weak_ptr<int>(m_lifetime)]
        (auto response) {
            if (lifetime.expired())
                return;

            m_pending = false;

            if (!response || !response->ok
                || !response->result.isArray()
                || response->result.size() > 256) {
                m_ready = false;
                if (onError)
                    onError();
                return;
            }

            std::vector<std::string> entries;

            for (const auto& value : response->result.toArray()) {
                const auto id = value.toString();

                if (!value.isString()
                    || !validIdentifier(id)
                    || std::find(entries.begin(), entries.end(), id)
                        != entries.end()) {
                    m_ready = false;
                    if (onError)
                        onError();
                    return;
                }

                entries.push_back(id);
            }

            m_entries = std::move(entries);
            m_ready = true;

            if (onChanged)
                onChanged();
        });

    if (!submitted)
        m_pending = false;

    return submitted;
}

std::string DockPins::configurationPath()
{
    const char* xdg = std::getenv("XDG_CONFIG_HOME");

    const auto config =
        xdg && std::filesystem::path(xdg).is_absolute()
        ? std::filesystem::path(xdg)
        : std::filesystem::path(base::paths::configHome());

    return (config / "nordos" / "dock.conf").string();
}

const std::vector<std::string>& DockPins::entries() const
{
    return m_entries;
}

bool DockPins::contains(const std::string& id) const
{
    return std::find(m_entries.begin(), m_entries.end(), id)
        != m_entries.end();
}

bool DockPins::validIdentifier(const std::string& id)
{
    if (id.empty() || id.size() > 128
        || !isAlphanumeric(id.front()))
        return false;

    return std::all_of(id.begin(), id.end(), [](char c) {
        return isAlphanumeric(c)
            || c == '.' || c == '_' || c == '-';
    });
}

bool DockPins::add(const std::string& id)
{
    if (!ready())
        return false;

    if (!validIdentifier(id))
        return false;

    if (contains(id))
        return true;

    auto updated = m_entries;
    updated.push_back(id);

    return save(updated);
}

bool DockPins::remove(const std::string& id)
{
    if (!ready())
        return false;

    if (!contains(id))
        return true;

    auto updated = m_entries;
    std::erase(updated, id);

    return save(updated);
}

bool DockPins::save(const std::vector<std::string>& entries)
{
    if (m_client) {
        if (!ready() || entries.size() > 256)
            return false;

        m_pending = true;

        const bool submitted = m_client->writeDockPins(
            entries,
            [this, entries,
             lifetime = std::weak_ptr<int>(m_lifetime)]
            (auto response) {
                if (lifetime.expired())
                    return;

                m_pending = false;

                base::json::Value::Array expected;

                for (const auto& id : entries)
                    expected.emplace_back(id);

                if (!response || !response->ok
                    || !(response->result ==
                        base::json::Value(std::move(expected)))) {
                    // The persisted state may be uncertain.
                    // Require a fresh read before another write.
                    m_ready = false;

                    if (onError)
                        onError();

                    return;
                }

                m_entries = entries;

                if (onChanged)
                    onChanged();
            });

        if (!submitted)
            m_pending = false;

        return submitted;
    }

    const auto parent =
        std::filesystem::path(m_path).parent_path();

    std::error_code error;

    if (!parent.empty())
        std::filesystem::create_directories(parent, error);

    if (error)
        return false;

    base::Settings settings(m_path);
    settings.setValue(pinsKey, entries);

    if (!settings.sync())
        return false;

    m_entries = entries;
    return true;
}

} // namespace nord::shell
