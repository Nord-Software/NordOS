#pragma once

#include <string>
#include <vector>

namespace nord::shell {

class DockPins
{
public:
    explicit DockPins(std::string path = configurationPath());

    static std::string configurationPath();

    const std::vector<std::string>& entries() const;
    bool contains(const std::string& id) const;

    bool add(const std::string& id);
    bool remove(const std::string& id);

private:
    static bool validIdentifier(const std::string& id);
    bool save(const std::vector<std::string>& entries);

    std::string m_path;
    std::vector<std::string> m_entries;
};

} // namespace nord::shell
