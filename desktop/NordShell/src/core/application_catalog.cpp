#include "core/application_catalog.h"
#include "core/system_client.h"

#include "base/json.h"
#include "base/paths.h"

#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <optional>
#include <string_view>
#include <unordered_set>
#include <utility>

namespace nord::shell {
namespace {

constexpr std::size_t maxDiscoveryBytes = 4 * 1024 * 1024;

// Match the User API identifier grammar. Never interpret a display name,
// desktop file, executable path or arbitrary command as a launch target.
bool validIdentifier(std::string_view id)
{
    constexpr std::string_view allowed =
        "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-";
    return !id.empty() && id.size() <= 128
        && id.front() != '.' && id.front() != '_' && id.front() != '-'
        && id.find_first_not_of(allowed) == std::string_view::npos;
}

bool printable(std::string_view text)
{
    return std::none_of(text.begin(), text.end(),
        [](unsigned char c) { return c < 0x20 || c == 0x7f; });
}

std::string presentationIcon(std::string icon)
{
    if (icon == "application-x-executable")
        return {};
    if (validIdentifier(icon))
        return icon;
    // Absolute artwork comes from the protected application catalog.
    if (icon.starts_with("/ApplicationSpace/") && icon.size() <= 4096
        && printable(icon) && icon.find("/../") == std::string::npos
        && !icon.ends_with("/.."))
        return icon;
    return {};
}

std::optional<std::vector<ApplicationEntry>> parseDiscoveryRecords(
    const base::json::Value& result);

std::optional<std::vector<ApplicationEntry>> parseDiscovery(std::string_view output)
{
    const auto reply = base::json::Value::parse(output);
    if (!reply || (*reply)["version"].toDouble() != 1
        || !(*reply)["ok"].toBool() || !(*reply)["result"].isArray())
        return std::nullopt;

    return parseDiscoveryRecords((*reply)["result"]);
}

std::optional<std::vector<ApplicationEntry>> parseDiscoveryRecords(
    const base::json::Value& result)
{
    if (!result.isArray())
        return std::nullopt;

    std::vector<ApplicationEntry> apps;
    std::unordered_set<std::string> seen;
    const auto& records = result.toArray();
    for (const auto& record : records) {
        auto id = record["id"].toString();
        if (!validIdentifier(id) || record["status"].toString() != "installed"
            || !seen.insert(id).second)
            continue;

        auto name = record["name"].toString();
        if (name.size() > 512 || !printable(name)
            || name.find_first_not_of(' ') == std::string::npos)
            name = id;
        apps.push_back({std::move(id), std::move(name),
                        presentationIcon(record["icon"].toString()),
                        record["runtime_available"].toBool()});
    }
    if (!records.empty() && apps.empty())
        return std::nullopt;
    return apps;
}

} // namespace

ApplicationCatalog::ApplicationCatalog(std::string userApi)
    : m_userApi(std::move(userApi))
{
    m_deadline.setSingleShot(true);
    m_deadline.onTimeout = [this] { m_discovery.kill(); };
    m_refreshTimer.setSingleShot(true);
    m_refreshTimer.onTimeout = [this] { refresh(); };
    m_discovery.setStandardErrorForwarded(true);
    m_discovery.onStandardOutput = [this](std::string_view) {
        if (m_discovery.standardOutput().size() > maxDiscoveryBytes)
            m_discovery.kill();
    };
    m_discovery.onFinished = [this](int code, bool crashed) {
        m_deadline.stop();
        if (!m_open)
            return;
        // A notification during discovery supersedes the in-flight result.
        if (std::exchange(m_refreshQueued, false))
            return refresh();
        const auto& output = m_discovery.standardOutput();
        if (!crashed && code == 0 && output.size() <= maxDiscoveryBytes) {
            if (auto apps = parseDiscovery(output)) {
                publish(State::Ready, std::move(*apps));
                return;
            }
        }
        publish(State::Unavailable);
    };
}

ApplicationCatalog::ApplicationCatalog(SystemClient& client)
    : ApplicationCatalog(std::string{})
{
    m_systemClient = &client;
}

ApplicationCatalog::~ApplicationCatalog()
{
    m_lifetime.reset();
    close();
}

void ApplicationCatalog::publish(State state, std::vector<ApplicationEntry> entries)
{
    m_state = state;
    m_entries = std::move(entries);
    if (onChanged)
        onChanged();
}

void ApplicationCatalog::open(const std::string& revisionFile)
{
    m_open = true;

    if (m_systemClient) {
        m_systemClient->onCatalogChanged =
            [this, lifetime = std::weak_ptr<int>(m_lifetime)] {
                if (!lifetime.expired() && m_open)
                    scheduleRefresh();
            };

        refresh();
        return;
    }

    // Legacy development sessions only.
    // System publication and per-user provisioning are separate operations.
    // Subscribe before the first query so neither can race the initial result.
    m_revision = base::FileWatch::file(revisionFile, [this] { scheduleRefresh(); });
    const auto* env = std::getenv("HOME");
    const std::string home = env && *env == '/' ? env : base::paths::home();
    watchRegistrations(m_applications, home + "/Applications");
    watchRegistrations(m_games, home + "/Games");
    refresh();
}

void ApplicationCatalog::watchRegistrations(RegistrationWatch& watch, const std::string& path)
{
    // Observe invalidations only. Never enumerate, open or interpret pointers.
    // The parent watch also handles an absent or replaced category directory.
    const auto attach = [this, &watch, path] {
        watch.entries = base::FileWatch::directory(path, [this](const std::string& name) {
            if (name.empty() || name.ends_with(".nord") || name.ends_with(".app"))
                scheduleRefresh();
        }, [this] { scheduleRefresh(); });
    };
    watch.folder = base::FileWatch::file(path, [this, attach] {
        attach();
        scheduleRefresh();
    });
    attach();
}

void ApplicationCatalog::scheduleRefresh()
{
    if (!m_open)
        return;

    if (m_systemDiscoveryActive || m_discovery.isRunning()) {
        m_refreshQueued = true;
        return;
    }
    // Coalesce link/rename events and batches without polling or delaying
    // discovery indefinitely during a stream of changes.
    if (!m_refreshTimer.isActive())
        m_refreshTimer.start(std::chrono::milliseconds(50));
}

void ApplicationCatalog::close()
{
    m_open = false;

    if (m_systemClient)
        m_systemClient->onCatalogChanged = {};
    m_refreshTimer.stop();
    m_revision.reset();
    m_applications = {};
    m_games = {};
    m_refreshQueued = false;
}

void ApplicationCatalog::refresh()
{
    if (!m_open)
        return;

    m_refreshTimer.stop();
    if (m_systemDiscoveryActive || m_discovery.isRunning()) {
        m_refreshQueued = true;
        return;
    }
    publish(State::Loading);

    if (m_systemClient) {
        m_systemDiscoveryActive = true;

        const bool submitted = m_systemClient->discover(
            [this, lifetime = std::weak_ptr<int>(m_lifetime)]
            (std::optional<SystemResponse> response) {
                if (lifetime.expired())
                    return;

                m_systemDiscoveryActive = false;

                if (!m_open)
                    return;

                if (std::exchange(m_refreshQueued, false))
                    return refresh();

                if (response && response->ok) {
                    if (auto apps = parseDiscoveryRecords(
                            response->result)) {
                        publish(State::Ready, std::move(*apps));
                        return;
                    }
                }

                publish(State::Unavailable);
            });

        if (!submitted) {
            m_systemDiscoveryActive = false;
            publish(State::Unavailable);
        }

        return;
    }

    if (m_discovery.start(m_userApi, {"discover"}))
        m_deadline.start(std::chrono::seconds(10));
    else
        publish(State::Unavailable);
}

bool ApplicationCatalog::available(const std::string& id) const
{
    return std::any_of(m_entries.begin(), m_entries.end(),
        [&](const auto& entry) { return entry.id == id && entry.available; });
}

ApplicationCatalog::Launch ApplicationCatalog::launch(const std::string& id)
{
    if (!available(id))
        return Launch::Unavailable;

    if (m_systemClient) {
        if (!m_systemSessions.insert(id).second)
            return Launch::Active;

        const bool submitted = m_systemClient->launch(
            id,
            [this, id,
             lifetime = std::weak_ptr<int>(m_lifetime)]
            (std::optional<SystemResponse> response) {
                if (lifetime.expired())
                    return;

                m_systemSessions.erase(id);

                const bool success =
                    response && response->ok
                    && response->result.isObject()
                    && response->result["application"].toString() == id
                    && response->result["state"].toString() == "exited"
                    && response->result["exit_code"].isNumber()
                    && response->result["exit_code"].toDouble() == 0;

                if (onExited)
                    onExited(id, success);
            });

        if (!submitted) {
            m_systemSessions.erase(id);
            return Launch::Failed;
        }

        return Launch::Started;
    }

    // The API waits for the app to exit. Keep each child on the event loop
    // across Dashboard refreshes and never buffer a running app's output.
    auto [session, inserted] = m_sessions.try_emplace(id);
    if (!inserted)
        return Launch::Active;

    auto& process = session->second;
    process.setOutputForwarded(true);
    process.setOomProtectionDropped(true);
    process.onFinished = [this, id](int code, bool crashed) {
        m_sessions.erase(id);
        if (onExited)
            onExited(id, !crashed && code == 0);
    };
    if (!process.start(m_userApi, {"launch", id})) {
        m_sessions.erase(session);
        return Launch::Failed;
    }
    return Launch::Started;
}

} // namespace nord::shell
