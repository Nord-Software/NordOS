#pragma once

#include <functional>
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
    DockView();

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
    ui::Column* m_rail = nullptr;
    DockItem* m_launcher = nullptr;
    ui::View* m_gridClip = nullptr;
    ApplicationGrid* m_grid = nullptr;

    bool m_expanded = false;
    double m_gridExtent = 0.0;
    double m_revealWidth = 96.0;
};

}
