#pragma once

#include <functional>
#include <memory>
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
    explicit DockView(ui::TrustedConnection& trusted);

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

    void updateWritePin();
    void activateApplication(const std::string& id, bool fromPin);

    ApplicationCatalog m_catalog;
    DockApplication::State m_writeState = DockApplication::State::Closed;
    std::unique_ptr<DockApplication> m_writeWindows;
    DockItem* m_write = nullptr;
    ui::Column* m_rail = nullptr;
    DockItem* m_launcher = nullptr;
    ui::View* m_gridClip = nullptr;
    ApplicationGrid* m_grid = nullptr;

    bool m_expanded = false;
    double m_gridExtent = 0.0;
    double m_revealWidth = 96.0;
};

}
