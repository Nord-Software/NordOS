#pragma once

#include <algorithm>
#include <cctype>
#include <filesystem>
#include <functional>
#include <memory>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "core/application_catalog.h"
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
            "Documents and media are previews");

        previewNotice->setFontSize(12);

        dashboard->setSpacing(
            Theme::current().mediumSpacing);

        constexpr LayoutHints fullWidth{.fillWidth = true, .margins = {}};
        dashboard->setLayoutHints(fullWidth);

        auto* search = dashboard->addChild<SearchField>(
            "Search User Space");

        search->setLayoutHints(fullWidth);

        m_search = search;

        auto* categories = dashboard->addChild<SegmentedControl>(
            std::vector<std::string>{}, SegmentedControl::Style::Options);
        m_categories = categories;
        setCategoryLabels(false);

        categories->setLayoutHints(fullWidth);

        m_status = dashboard->addChild<Label>("");
        m_status->setElide(Label::Elide::Right);
        m_status->setLayoutHints(fullWidth);
        m_status->setVisible(false);

        // Full-width application and document sections.

        m_apps = dashboard->addChild<ContentSection>(
            "Applications", 6, 86., 132., true);

        auto* documents =
            dashboard->addChild<ContentSection>(
                "Documents", 4, 120., 280., true);

        m_apps->setLayoutHints(fullWidth);
        documents->setLayoutHints(fullWidth);

        // Responsive, adjacent media sections.

        auto* media = dashboard->addChild<ContentGrid>(
            2, 260.);

        media->setLayoutHints(fullWidth);

        auto* music = media->addChild<ContentSection>(
            "Music", 3, 76., 190.);

        auto* videos = media->addChild<ContentSection>(
            "Videos", 2, 110., 280.);

        // Non-application categories are still previews. They have no
        // application identifier and must never enter the launch path.
        const auto addTile = [this](
            ContentSection* section,
            std::unique_ptr<DashboardPreview> preview,
            std::string name,
            double ratio,
            int category)
        {
            const auto pigment = preview->pigment();
            auto* tile = section->grid()->addChild<ContentTile>(
                std::move(preview), name, "", ratio);
            tile->setPreviewPigment(pigment);
            tile->setToolTip("Preview only");
            m_entries.push_back({tile, std::move(name), category});
        };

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

        empty->setLayoutHints(fullWidth);
        empty->setVisible(false);

        // Shared category and search filtering.

        const auto refresh = [
            this, categories, search,
            documents, music, videos, media, empty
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

            for (const auto& entry : m_entries) {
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

            const bool showStatus =
                (selected == 0 || selected == 1) && !m_message.empty();
            m_status->setVisible(showStatus);
            m_apps->setVisible(visible[1]);
            documents->setVisible(visible[2]);
            music->setVisible(visible[3]);
            videos->setVisible(visible[4]);

            media->setVisible(
                visible[3] || visible[4]);

            empty->setVisible(
                !(showStatus || visible[1] || visible[2] ||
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

        search->onAccepted = [this] {
            const Entry* match = nullptr;

            for (const auto& entry : m_entries) {
                if (!entry.tile->isVisible())
                    continue;

                if (match)
                    return;

                match = &entry;
            }

            if (match && match->tile->isEnabled() && match->tile->onActivated)
                match->tile->onActivated();
        };

        m_apps->onViewAll = [this, categories] {
            categories->setCurrentIndex(1);
            m_refresh();
        };

        documents->onViewAll = [this, categories] {
            categories->setCurrentIndex(2);
            m_refresh();
        };

        m_catalog.onChanged = [this] { rebuildApplications(); };
        m_catalog.onExited = [this](const std::string& id, bool success) {
            if (success)
                return;
            // A failed launch or session can finish after the grid has
            // closed. Report it without stealing focus from another window.
            m_launchError = "Application " + id + " exited with an error.";
            if (isVisible() && m_catalog.state() == ApplicationCatalog::State::Ready)
                showMessage(m_launchError);
        };

        m_refresh();
    }

    void setDashboardOpen(bool open)
    {
        if (open)
            m_catalog.open();
        else
            m_catalog.close();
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
        const bool compact = localRect().width < 680.;
        if (compact != m_compact)
            setCategoryLabels(compact);
        m_scroll->setGeometry(localRect());
    }

private:
    void setCategoryLabels(bool compact)
    {
        m_compact = compact;
        m_categories->setItems({
            "All", compact ? "Apps" : "Applications", "Documents", "Music", "Videos"
        });
        m_categories->setItemIcons({
            "grid", "nord-category-apps", "file", "nord-category-music", "nord-category-videos"
        });
    }

    struct Entry {
        ui::ContentTile* tile;
        std::string name;
        int category;
    };

    void showMessage(std::string message)
    {
        m_message = std::move(message);
        m_status->setText(m_message);
        m_refresh();
    }

    void activate(const ApplicationEntry& app)
    {
        using Launch = ApplicationCatalog::Launch;
        switch (m_catalog.launch(app.id)) {
        case Launch::Started:
            // The User API process can live as long as the application.
            // Release the desktop before the first app window is mapped.
            m_launchError.clear();
            if (onSelected)
                onSelected();
            break;
        case Launch::Active:
            showMessage(app.name + " is already open or starting.");
            break;
        case Launch::Unavailable:
            showMessage("This application is unavailable.");
            break;
        case Launch::Failed:
            showMessage("Could not start the User API.");
            break;
        }
    }

    void rebuildApplications()
    {
        using namespace ui;
        using dashboard_detail::DashboardPreview;
        using State = ApplicationCatalog::State;

        std::erase_if(m_entries, [](const Entry& entry) {
            return entry.category == 1;
        });
        auto* grid = m_apps->grid();
        while (!grid->children().empty())
            grid->takeChild(grid->children().back().get());

        if (m_catalog.state() == State::Loading)
            return showMessage("Loading applications…");
        if (m_catalog.state() == State::Unavailable)
            return showMessage("Could not load applications. Reopen the Dashboard to retry.");
        if (m_catalog.entries().empty())
            return showMessage("No applications registered for this account.");

        for (const auto& app : m_catalog.entries()) {
            std::unique_ptr<View> preview;
            std::optional<Color> pigment;
            if (!app.icon.empty()) {
                auto artwork = std::make_unique<ThemeIcon>(app.icon, 56.);
                try {
                    if (!artwork->path().empty())
                        preview = std::move(artwork);
                } catch (const std::filesystem::filesystem_error&) {
                    // A package can be removed between discovery and painting.
                }
            }
            if (!preview) {
                const auto label = app.name.starts_with("Nord ") && app.name.size() > 5
                    ? app.name.substr(5) : app.name;
                const auto initial = label.substr(0, 1);
                const auto glyph = static_cast<unsigned char>(initial[0]) < 128
                    ? initial : app.id.substr(0, 1);
                auto fallback = std::make_unique<DashboardPreview>(
                    glyph, 1., std::hash<std::string>{}(app.id) % 6);
                pigment = fallback->pigment();
                preview = std::move(fallback);
            }

            auto* tile = grid->addChild<ContentTile>(
                std::move(preview), app.name, app.available ? "" : "Unavailable");
            tile->setPreviewPigment(pigment);
            tile->setEnabled(app.available);
            tile->setToolTip(app.available ? app.name : "Required runtime unavailable");
            tile->onActivated = [this, app] { activate(app); };
            m_entries.push_back({tile, app.name, 1});
        }
        showMessage(std::exchange(m_launchError, {}));
    }

    ApplicationCatalog m_catalog;
    ui::ContentSection* m_apps = nullptr;
    ui::Label* m_status = nullptr;
    std::string m_message;
    std::string m_launchError;
    std::vector<Entry> m_entries;
    ui::SearchField* m_search = nullptr;
    ui::SegmentedControl* m_categories = nullptr;
    bool m_compact = false;
    ui::ScrollView* m_scroll = nullptr;

    std::function<void()> m_refresh;
};

} // namespace nord::shell
