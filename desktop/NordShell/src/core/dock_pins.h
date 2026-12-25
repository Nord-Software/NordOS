#pragma once

#include <functional>
#include <memory>
#include <string>
#include <vector>

namespace nord::shell {

class SystemClient;

class DockPins
{
public:
    explicit DockPins(std::string path = configurationPath());

    explicit DockPins(SystemClient* client);
    ~DockPins();

    DockPins(const DockPins&) = delete;
    DockPins& operator=(const DockPins&) = delete;

    bool ready() const { return m_ready && !m_pending; }
    bool refresh();

    std::function<void()> onChanged;
    std::function<void()> onError;

    static std::string configurationPath();

    const std::vector<std::string>& entries() const;
    bool contains(const std::string& id) const;

    bool add(const std::string& id);
    bool remove(const std::string& id);

private:
    static bool validIdentifier(const std::string& id);
    bool save(const std::vector<std::string>& entries);

    SystemClient* m_client = nullptr;
    bool m_ready = true;
    bool m_pending = false;
    std::shared_ptr<int> m_lifetime = std::make_shared<int>(0);

    std::string m_path;
    std::vector<std::string> m_entries;
};

} // namespace nord::shell
