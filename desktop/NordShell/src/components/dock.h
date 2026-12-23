#pragma once

#include <functional>
#include <map>
#include <memory>
#include "core/dock_group.h"
#include "core/application_catalog.h"
#include "ui/trusted_connection.h"
#include "ui/view.h"

namespace nord::ui {
class Column;
}

namespace nord::shell {

class DockItem;
class ApplicationGrid;

class DockView final : public ui::View
{
public:
    DockView(ui::TrustedConnection& trusted, ui::Window& window);

    bool expanded() const { return m_expanded; }

    void setExpanded(bool expanded);
    void setGridExtent(double width);
    void setRevealWidth(double width);
    void finishCollapse();

    std::function<void(bool)> onExpansionChanged;

protected:
    void layout() override;
    void paint(ui::Painter& painter) override;

private:
    using DockApplication = ui::TrustedConnection::DockApplication;

    void taskChanged(uint32_t token, const std::string& appId, DockApplication::State state);
    void updateTargets();
    void updateWritePin();
    bool controlGroup(const DockKey& key, bool toggle, bool cycle);
    DockItem* addTaskItem(const DockKey& key);
    void activateApplication(const std::string& id, bool fromPin);

    ApplicationCatalog m_catalog;
    DockApplication::State m_writeState = DockApplication::State::Closed;
    struct Group {
        DockGroup windows;
        DockItem* item = nullptr;
    };
    std::map<DockKey, Group> m_groups;
    std::unique_ptr<ui::TrustedConnection::DockTasks> m_tasks;
    std::unique_ptr<DockApplication> m_writeWindows;
    ui::Column* m_taskList = nullptr;
    DockItem* m_write = nullptr;
    DockItem* m_gallery = nullptr;
    int m_galleryRequest = -1;
    ui::Column* m_rail = nullptr;
    DockItem* m_launcher = nullptr;
    ui::View* m_gridClip = nullptr;
    ApplicationGrid* m_grid = nullptr;

    bool m_expanded = false;
    double m_gridExtent = 0.0;
    double m_revealWidth = 96.0;
};

}
