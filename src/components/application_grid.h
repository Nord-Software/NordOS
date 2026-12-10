#pragma once

#include <algorithm>
#include <cctype>
#include <cstdio>
#include <functional>
#include <memory>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "ui/content_tile.h"
#include "ui/content_grid.h"
#include "ui/icon.h"
#include "ui/label.h"
#include "ui/layout.h"
#include "ui/scroll_view.h"
#include "ui/search_field.h"
#include "ui/segmented_control.h"
#include "ui/theme.h"

namespace nord::shell {

namespace dashboard_detail {

using namespace nord::ui;

class DashboardPreview : public View
{
public:
    DashboardPreview(
        std::string glyph,
        double aspectRatio,
        int variant)
        : m_aspectRatio(aspectRatio),
          m_variant(variant)
    {
        const bool music = glyph == "\u266a";
        const bool video = glyph == "\u25b6";

        m_glyph = addChild<Label>(std::move(glyph));

        if (music || video) {
            m_symbol = addChild<Icon>(
                music
                    ? "nord-category-music"
                    : "nord-category-videos",
                32.);

            m_symbol->setRecessed(true);
            m_glyph->setVisible(false);
        }
        m_glyph->setFontSize(32);
        m_glyph->setWeight(600);
        m_glyph->setRecessed(true);
        m_glyph->setTextAlignment(
            Label::TextAlignment::Center);
        m_glyph->setVerticallyCentered(true);
    }

    SizeF sizeHint() const override
    {
        return {104., 104. / m_aspectRatio};
    }

    Color pigment() const
    {
        static const Color pigments[] = {
            Color::rgb(0x40B5BC),
            Color::rgb(0xC89B58),
            Color::rgb(0x9474CF),
            Color::rgb(0x4CA68C),
            Color::rgb(0x538FCB),
            Color::rgb(0xC36F89)
        };

        return pigments[std::clamp(m_variant, 0, 5)];
    }

protected:
    void layout() override
    {
        m_glyph->setGeometry(localRect());

        if (m_symbol)
            m_symbol->setGeometry(localRect());
    }

private:
    Label* m_glyph = nullptr;
    Icon* m_symbol = nullptr;
    double m_aspectRatio;
    int m_variant;
};

} // namespace dashboard_detail

class ApplicationGrid final : public ui::View
{
public:
    ApplicationGrid()
    {
        using namespace ui;
        using dashboard_detail::DashboardPreview;

        setClipsChildren(true);

        m_scroll = addChild<ScrollView>();
        m_scroll->setElastic(false);

        auto* dashboard = m_scroll->setContent<Column>();

        dashboard->setMargins(Margins::all(24));

        auto* heading = dashboard->addChild<Label>(
            "Nord Dashboard");

        heading->setFontSize(25);
        heading->setWeight(600);

        auto* previewNotice = dashboard->addChild<Label>(
            "Development preview");

        previewNotice->setFontSize(12);

        dashboard->setSpacing(
            Theme::current().mediumSpacing);

        dashboard->setLayoutHints({
            .fillWidth = true
        });

        auto* search = dashboard->addChild<SearchField>(
            "Search User Space");

        search->setLayoutHints({.fillWidth = true});

        m_search = search;

        auto* categories =
            dashboard->addChild<SegmentedControl>(
                std::vector<std::string>{
                    "All",
                    "Applications",
                    "Documents",
                    "Music",
                    "Videos"
                },
                SegmentedControl::Style::Options);

        m_categories = categories;

        categories->setItemIcons({
            "grid",
            "nord-category-apps",
            "file",
            "nord-category-music",
            "nord-category-videos"
        });

        categories->setLayoutHints({
            .fillWidth = true
        });

        // Full-width application and document sections.

        auto* apps = dashboard->addChild<ContentSection>(
            "Applications", 6, 86., 132., true);

        auto* documents =
            dashboard->addChild<ContentSection>(
                "Documents", 4, 120., 280., true);

        apps->setLayoutHints({.fillWidth = true});
        documents->setLayoutHints({.fillWidth = true});

        // Responsive, adjacent media sections.

        auto* media = dashboard->addChild<ContentGrid>(
            2, 260.);

        media->setLayoutHints({.fillWidth = true});

        auto* music = media->addChild<ContentSection>(
            "Music", 3, 76., 190.);

        auto* videos = media->addChild<ContentSection>(
            "Videos", 2, 110., 280.);

        struct Entry {
            ContentTile* tile;
            std::string name;
            int category;
        };

        auto entries =
            std::make_shared<std::vector<Entry>>();

        const auto addTile = [&](
            ContentSection* section,
            std::unique_ptr<View> preview,
            std::string name,
            double ratio,
            int category)
        {
            std::optional<Color> pigment;

            if (auto* sample =
                    dynamic_cast<DashboardPreview*>(
                        preview.get())) {
                pigment = sample->pigment();
            }

            auto* tile =
                section->grid()->addChild<ContentTile>(
                    std::move(preview),
                    name,
                    "",
                    ratio);

            tile->setPreviewPigment(pigment);

            entries->push_back({
                tile, name, category
            });

            tile->onActivated = [this, name] {
                select(name);
            };

            return tile;
        };

        // Use available icon-theme artwork without recoloring
        // or imposing additional icon containers.

        const auto addApp = [&](
            const char* name,
            const char* icon,
            const char* fallback,
            int variant)
        {
            auto artwork =
                std::make_unique<ThemeIcon>(icon, 56.);

            std::unique_ptr<View> preview;

            if (!artwork->path().empty()) {
                preview = std::move(artwork);
            } else {
                preview =
                    std::make_unique<DashboardPreview>(
                        fallback, 1., variant);
            }

            addTile(
                apps,
                std::move(preview),
                name, 1., 1);
        };

        addApp("Browser", "web-browser", "B", 0);
        addApp("Write", "accessories-text-editor", "W", 1);
        addApp("Files", "system-file-manager", "F", 4);
        addApp("Settings", "preferences-system", "S", 5);
        addApp("App Center", "system-software-install", "A", 2);
        addApp("Terminal", "utilities-terminal", "T", 3);
        addApp("Toolkit Gallery", "applications-graphics", "G", 4);
        addApp("Music", "multimedia-player", "M", 5);

        // Landscape document previews, as in the concept.

        for (const char* name : {
            "Project notes",
            "Manuscript",
            "Design report",
            "Development"
        }) {
            addTile(
                documents,
                std::make_unique<DashboardPreview>(
                    "DOC", 2.4, 1),
                name, 2.4, 2);
        }

        // Music: three compact artwork previews.

        addTile(
            music,
            std::make_unique<DashboardPreview>(
                "\u266a", 1.2, 0),
            "Boreal", 1.9, 3);

        addTile(
            music,
            std::make_unique<DashboardPreview>(
                "\u266a", 1.2, 2),
            "Aurora", 1.9, 3);

        addTile(
            music,
            std::make_unique<DashboardPreview>(
                "\u266a", 1.2, 3),
            "Tundra", 1.9, 3);

        // Videos: two wide thumbnails.

        addTile(
            videos,
            std::make_unique<DashboardPreview>(
                "\u25b6", 2., 3),
            "Mountain film", 2.6, 4);

        addTile(
            videos,
            std::make_unique<DashboardPreview>(
                "\u25b6", 2., 0),
            "Northern coast", 2.6, 4);

        auto* empty = dashboard->addChild<Label>(
            "No matching items");

        empty->setTextAlignment(
            Label::TextAlignment::Center);

        empty->setLayoutHints({.fillWidth = true});
        empty->setVisible(false);

        // Shared category and search filtering.

        const auto refresh = [
            categories, search, entries,
            apps, documents, music, videos, media, empty
        ] {
            const int selected =
                categories->currentIndex();

            const auto lowercase = [](std::string text) {
                for (auto& c : text) {
                    c = static_cast<char>(
                        std::tolower(
                            static_cast<unsigned char>(c)));
                }
                return text;
            };

            const auto query = lowercase(search->text());

            bool visible[5] = {};

            for (const auto& entry : *entries) {
                const bool matchesCategory =
                    selected == 0 ||
                    selected == entry.category;

                const bool matchesSearch =
                    query.empty() ||
                    lowercase(entry.name).find(query)
                        != std::string::npos;

                const bool show =
                    matchesCategory && matchesSearch;

                entry.tile->setVisible(show);

                if (show)
                    visible[entry.category] = true;
            }

            apps->setVisible(visible[1]);
            documents->setVisible(visible[2]);
            music->setVisible(visible[3]);
            videos->setVisible(visible[4]);

            media->setVisible(
                visible[3] || visible[4]);

            empty->setVisible(
                !(visible[1] || visible[2] ||
                  visible[3] || visible[4]));
        };

        m_refresh = [this, refresh] {
            refresh();
            m_scroll->setScrollPosition({0, 0});
            m_scroll->requestLayout();
        };

        categories->onCurrentChanged =
            [this](int) { m_refresh(); };

        search->onTextChanged = [this] {
            m_refresh();
        };

        search->onAccepted = [this, entries] {
            const Entry* match = nullptr;

            for (const auto& entry : *entries) {
                if (!entry.tile->isVisible())
                    continue;

                if (match)
                    return;

                match = &entry;
            }

            if (match)
                select(match->name);
        };

        apps->onViewAll = [this, categories] {
            categories->setCurrentIndex(1);
            m_refresh();
        };

        documents->onViewAll = [this, categories] {
            categories->setCurrentIndex(2);
            m_refresh();
        };

        m_refresh();
    }

    void focusSearch()
    {
        m_search->setFocus();
    }

    void resetSearch()
    {
        m_categories->setCurrentIndex(0);
        m_search->clear();

        if (m_refresh)
            m_refresh();

        m_scroll->setScrollPosition({0, 0});
    }

    std::function<void()> onSelected;

protected:
    void layout() override
    {
        m_scroll->setGeometry(localRect());
    }

private:
    void select(const std::string& name)
    {
        // Provisional catalog only. Real activation
        // must be provided by the NordOS User API.

        std::printf(
            "Dashboard preview activation: %s\\n",
            name.c_str());

        std::fflush(stdout);

        if (onSelected)
            onSelected();
    }

    ui::SearchField* m_search = nullptr;
    ui::SegmentedControl* m_categories = nullptr;
    ui::ScrollView* m_scroll = nullptr;

    std::function<void()> m_refresh;
};

} // namespace nord::shell
