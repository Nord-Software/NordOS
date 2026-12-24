#pragma once

#include "base/file_watcher.h"
#include "base/process.h"
#include "base/timer.h"

#include <functional>
#include <map>
#include <memory>
#include <set>
#include <string>
#include <vector>

namespace nord::shell {

class SystemClient;

struct ApplicationEntry {
    std::string id;
    std::string name;
    std::string icon;
    bool available;
};

// Only presentation metadata crosses into the shell. The User API resolves
// the registration again at launch and owns the confined application session.
class ApplicationCatalog final
{
public:
    enum class State { Loading, Ready, Unavailable };
    enum class Launch { Started, Active, Unavailable, Failed };

    explicit ApplicationCatalog(std::string userApi = "/usr/bin/nord-user-api");
    explicit ApplicationCatalog(SystemClient& client);
    ~ApplicationCatalog();


    void open(const std::string& revisionFile =
        "/ApplicationSpace/NordOS/System/Services/ApplicationCatalog/revision");
    void close();
    void refresh();
    State state() const { return m_state; }
    const std::vector<ApplicationEntry>& entries() const { return m_entries; }
    bool available(const std::string& id) const;
    bool hasSession(const std::string& id) const
    {
        return m_sessions.contains(id)
            || m_systemSessions.contains(id);
    }
    Launch launch(const std::string& id);

    std::function<void()> onChanged;
    std::function<void(const std::string& id, bool success)> onExited;

private:
    struct RegistrationWatch {
        base::FileWatch folder;
        base::FileWatch entries;
    };

    void watchRegistrations(RegistrationWatch& watch, const std::string& path);
    void scheduleRefresh();
    void publish(State state, std::vector<ApplicationEntry> entries = {});

    const std::string m_userApi;
    SystemClient* m_systemClient = nullptr;
    std::shared_ptr<int> m_lifetime = std::make_shared<int>(0);
    bool m_systemDiscoveryActive = false;

    State m_state = State::Loading;
    std::vector<ApplicationEntry> m_entries;
    base::Process m_discovery;
    base::Timer m_deadline;
    base::Timer m_refreshTimer;
    base::FileWatch m_revision;
    RegistrationWatch m_applications;
    RegistrationWatch m_games;
    bool m_open = false;
    bool m_refreshQueued = false;
    std::map<std::string, base::Process> m_sessions;
    std::set<std::string> m_systemSessions;
};

} // namespace nord::shell
