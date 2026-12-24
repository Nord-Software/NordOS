#pragma once

#include "ui/trusted_connection.h"

#include <algorithm>
#include <compare>
#include <cstdint>
#include <string>
#include <vector>

namespace nord::shell {

// No launch identifier is derived from a Wayland client. Empty app IDs are
// independent, even if several windows arrive without an ID at the same time.
struct DockKey {
    std::string appId;
    uint32_t anonymous = 0;
    bool registered = false;

    static DockKey forRegistration(const std::string& id)
    {
        return {id, 0, true};
    }

    static DockKey forIdentifiedTask(
        const std::string& appId,
        const std::string& registrationId,
        uint32_t token)
    {
        if (!registrationId.empty())
            return forRegistration(registrationId);

        return forTask(appId, token);
    }

    static DockKey forTask(const std::string& id, uint32_t token)
    {
        return {id, id.empty() ? token : 0};
    }
    auto operator<=>(const DockKey&) const = default;
};

class DockGroup
{
public:
    using State = ui::TrustedConnection::DockApplication::State;
    struct Task {
        uint32_t token;
        State state;
    };

    void change(uint32_t token, State state)
    {
        auto it = std::find_if(m_tasks.begin(), m_tasks.end(),
                               [token](const Task& t) { return t.token == token; });
        if (state == State::Closed) {
            if (it != m_tasks.end())
                m_tasks.erase(it);
            return;
        }
        if (it == m_tasks.end())
            m_tasks.push_back({token, state});
        else
            it->state = state;
        if (state == State::Focused)
            m_recent = token;
    }

    const std::vector<Task>& tasks() const { return m_tasks; }

    // Prefer focus, then visible windows, then minimized ones. A focus
    // transition doesn't reorder the sequence used for cycling.
    Task selected(bool cycle = false) const
    {
        if (m_tasks.empty())
            return {0, State::Closed};
        const auto score = [this](Task t) {
            return (t.state == State::Focused ? 4 : t.state == State::Running ? 2 : 0)
                + (t.token == m_recent);
        };
        auto it = std::max_element(m_tasks.begin(), m_tasks.end(),
                                   [&](Task a, Task b) { return score(a) < score(b); });
        if (cycle && ++it == m_tasks.end())
            it = m_tasks.begin();
        return *it;
    }

private:
    std::vector<Task> m_tasks;
    uint32_t m_recent = 0;
};

} // namespace nord::shell
