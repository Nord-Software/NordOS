#pragma once

#include <algorithm>
#include <cctype>
#include <cstdio>
#include <functional>
#include <string>
#include <vector>

#include "components/dock_item.h"

#include "ui/label.h"
#include "ui/layout.h"
#include "ui/scroll_view.h"
#include "ui/text_field.h"

namespace nord::shell {

class ApplicationGrid final : public ui::View
{
public:
    ApplicationGrid()
    {
        using namespace ui;

        setClipsChildren(true);

        m_heading = addChild<Label>("Applications");
        m_heading->setFontSize(25);
        m_heading->setWeight(600);

        m_search = addChild<TextField>();
        m_search->setPlaceholder("Search applications");
        m_search->setFontSize(15);

        m_section = addChild<Label>("All applications");
        m_section->setFontSize(15);
        m_section->setWeight(600);

        m_scroll = addChild<ScrollView>();
        m_scroll->setElastic(false);

        m_grid = m_scroll->setContent<Grid>(4);
        m_grid->setColumnSpacing(12);
        m_grid->setRowSpacing(16);
        m_grid->setMargins(Margins::all(8));

        addApplication("Nord Browser",
                       DockGlyph::Browser, 0x4CCAB6);

        addApplication("Nord Write",
                       DockGlyph::Write, 0xD4AC79);

        addApplication("Nord Files",
                       DockGlyph::Gallery, 0x77B8DB);

        addApplication("System Settings",
                       DockGlyph::Gallery, 0x819AAF);

        addApplication("App Center",
                       DockGlyph::Gallery, 0xA9A1E0);

        addApplication("Terminal",
                       DockGlyph::Gallery, 0x7BAE91);

        addApplication("Toolkit Gallery",
                       DockGlyph::Gallery, 0x79AEED);

        addApplication("Music",
                       DockGlyph::Gallery, 0xCB8DB3);

        m_empty = addChild<Label>(
            "No matching applications");

        m_empty->setTextAlignment(
            Label::TextAlignment::Center);

        m_empty->setVisible(false);

        m_search->onTextChanged = [this] {
            filter();
        };

        m_search->onAccepted = [this] {
            Entry* match = nullptr;

            for (auto& entry : m_entries) {
                if (!entry.tile->isVisible())
                    continue;

                if (match)
                    return;

                match = &entry;
            }

            if (match)
                select(match->name);
        };
    }

    void focusSearch()
    {
        m_search->setFocus();
    }

    void resetSearch()
    {
        m_search->clear();
        m_scroll->setScrollPosition({0, 0});
    }

    std::function<void()> onSelected;

protected:
    void layout() override
    {
        const auto bounds = localRect();

        constexpr double margin = 24;

        const double width =
            std::max(0.0, bounds.width - 2 * margin);

        m_heading->setGeometry(
            {margin, 18, width, 34});

        m_search->setGeometry(
            {margin, 66, width, 42});

        m_section->setGeometry(
            {margin, 126, width, 24});

        m_empty->setGeometry(
            {margin, 178, width, 40});

        m_grid->setColumns(
            std::max(1, int(width / 132)));

        m_scroll->setGeometry({
            margin,
            164,
            width,
            std::max(0.0, bounds.height - 188)
        });
    }

private:
    struct Entry {
        std::string name;
        ui::Column* tile;
    };

    static std::string lower(std::string text)
    {
        for (char& ch : text) {
            ch = char(std::tolower(
                static_cast<unsigned char>(ch)));
        }

        return text;
    }

    void addApplication(
        const std::string& name,
        DockGlyph glyph,
        uint32_t accent)
    {
        using namespace ui;

        auto* tile = m_grid->addChild<Column>();

        tile->setSpacing(5);

        tile->setLayoutHints({
            .preferredWidth = 116,
            .preferredHeight = 102
        });

        auto* icon = tile->addChild<DockItem>(
            name, glyph, Color::rgb(accent),
            DockState::Closed);

        icon->setLayoutHints({
            .alignment = Alignment::Center
        });

        icon->setToolTip(name + " (preview)");

        icon->onClicked = [this, name] {
            select(name);
        };

        auto* label = tile->addChild<Label>(name);

        label->setFontSize(12);

        label->setTextAlignment(
            Label::TextAlignment::Center);

        label->setLayoutHints({
            .fillWidth = true
        });

        m_entries.push_back({name, tile});
    }

    void filter()
    {
        const auto query = lower(m_search->text());

        int visible = 0;

        for (auto& entry : m_entries) {
            const bool matches =
                lower(entry.name).find(query)
                    != std::string::npos;

            entry.tile->setVisible(matches);

            if (matches)
                ++visible;
        }

        m_section->setText(
            query.empty()
                ? "All applications"
                : "Search results");

        m_empty->setVisible(visible == 0);

        m_scroll->setScrollPosition({0, 0});

        m_grid->requestLayout();
        m_scroll->requestLayout();
    }

    void select(const std::string& name)
    {
        // Provisional catalog: report selection without
        // attempting to launch uninstalled applications.
        std::printf(
            "Application Grid selection: %s\n",
            name.c_str());

        std::fflush(stdout);

        if (onSelected)
            onSelected();
    }

    ui::Label* m_heading = nullptr;
    ui::Label* m_section = nullptr;
    ui::Label* m_empty = nullptr;

    ui::TextField* m_search = nullptr;

    ui::ScrollView* m_scroll = nullptr;
    ui::Grid* m_grid = nullptr;

    std::vector<Entry> m_entries;
};

}
