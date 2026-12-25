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
#include "core/system_client.h"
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

class ApplicationTile final : public ContentTile
{
public:
    using ContentTile::ContentTile;

    std::function<void(PointF)> onContextRequested;

protected:
    void pointerPress(const PointerEvent& event) override
    {
        if (event.button == MouseButton::Right) {
            if (onContextRequested)
                onContextRequested(mapToWindow(event.position));
            return;
        }

        ContentTile::pointerPress(event);
    }

    void pointerRelease(const PointerEvent& event) override
    {
        if (event.button != MouseButton::Right)
            ContentTile::pointerRelease(event);
    }
};

} // namespace dashboard_detail

class ApplicationGrid final : public ui::View
{
public:
    ApplicationGrid()
    {
        using namespace ui;

        setClipsChildren(true);

        m_scroll = addChild<ScrollView>();
        m_scroll->setElastic(false);

        auto* dashboard = m_scroll->setContent<Column>();

        dashboard->setMargins(Margins::all(24));

        auto* heading = dashboard->addChild<Label>(
            "Nord Dashboard");

        heading->setFontSize(25);
        heading->setWeight(600);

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

        m_documents = documents;

        m_pictures = dashboard->addChild<ContentSection>(
            "Pictures", 4, 120., 280., true);
        m_pictures->setLayoutHints(fullWidth);

        // Responsive, adjacent media sections.

        auto* media = dashboard->addChild<ContentGrid>(
            2, 260.);

        media->setLayoutHints(fullWidth);

        auto* music = media->addChild<ContentSection>(
            "Music", 3, 76., 190.);

        auto* videos = media->addChild<ContentSection>(
            "Videos", 2, 110., 280.);

        m_music = music;
        m_videos = videos;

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

            bool visible[6] = {};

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
            m_pictures->setVisible(visible[5]);

            media->setVisible(
                visible[3] || visible[4]);

            empty->setVisible(
                !(showStatus || visible[1] || visible[2] ||
                  visible[3] || visible[4] || visible[5]));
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

        m_pictures->onViewAll = [this, categories] {
            categories->setCurrentIndex(5);
            m_refresh();
        };

        m_refresh();
    }

    // A session may finish while the Dashboard is closed. Keep its error
    // for the next open without moving focus away from another window.
    void reportLaunchError(std::string message)
    {
        m_launchError = std::move(message);
        if (isVisible())
            showMessage(m_launchError);
    }

    void showMessage(std::string message)
    {
        m_message = std::move(message);
        m_status->setText(m_message);
        m_refresh();
    }

    void updateApplications(const ApplicationCatalog& catalog)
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

        if (catalog.state() == State::Loading)
            return showMessage("Loading applications…");
        if (catalog.state() == State::Unavailable)
            return showMessage("Could not load applications. Reopen the Dashboard to retry.");
        if (catalog.entries().empty())
            return showMessage("No applications registered for this account.");

        for (const auto& app : catalog.entries()) {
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

            auto* tile = grid->addChild<dashboard_detail::ApplicationTile>(
                std::move(preview), app.name, app.available ? "" : "Unavailable");

            tile->onContextRequested = [this, id = app.id](PointF position) {
                if (onApplicationContextRequested)
                    onApplicationContextRequested(id, position);
            };
            tile->setPreviewPigment(pigment);
            tile->setEnabled(app.available);
            tile->setToolTip(app.available ? app.name : "Required runtime unavailable");
            tile->onActivated = [this, id = app.id] {
                if (onApplicationActivated)
                    onApplicationActivated(id);
            };
            m_entries.push_back({tile, app.name, 1});
        }
        showMessage(std::exchange(m_launchError, {}));
    }

    void refreshDocuments(SystemClient* client)
    {
        if (!client)
            return;

        client->discoverDocuments(
            [this, lifetime = std::weak_ptr<int>(m_documentLifetime)]
            (std::optional<SystemResponse> response) {
                if (lifetime.expired())
                    return;

                if (response && response->ok
                    && response->result.isArray())
                    updateDocuments(response->result);
            });
    }

    void updateDocuments(const base::json::Value& records)
    {
        using namespace ui;

        std::erase_if(m_entries, [](const Entry& entry) {
            return entry.category != 1;
        });

        for (auto* section : {
                m_documents, m_music, m_videos, m_pictures}) {
            auto* grid = section->grid();

            while (!grid->children().empty())
                grid->takeChild(grid->children().back().get());
        }

        for (const auto& record : records.toArray()) {
            const auto name = record["name"].toString();
            const auto location = record["location"].toString();

            if (name.empty() || name.size() > 1024)
                continue;

            ContentSection* section = nullptr;
            int category = 0;
            std::string glyph;

            if (location == "Documents") {
                section = m_documents;
                category = 2;
                glyph = "DOC";
            } else if (location == "Music") {
                section = m_music;
                category = 3;
                glyph = "\\u266a";
            } else if (location == "Videos") {
                section = m_videos;
                category = 4;
                glyph = "\\u25b6";
            } else if (location == "Pictures") {
                section = m_pictures;
                category = 5;
                glyph = "IMG";
            } else {
                continue;
            }

            auto preview =
                std::make_unique<dashboard_detail::DashboardPreview>(
                    glyph, 1.5,
                    std::hash<std::string>{}(name) % 6);

            const auto pigment = preview->pigment();

            auto* tile = section->grid()->addChild<ContentTile>(
                std::move(preview), name, location);

            tile->setPreviewPigment(pigment);
            tile->setToolTip(name);

            m_entries.push_back({tile, name, category});
        }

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

    std::function<void(const std::string&)> onApplicationActivated;
    std::function<void(const std::string&, ui::PointF)>
        onApplicationContextRequested;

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
            "All", compact ? "Apps" : "Applications", "Documents", "Music", "Videos", "Pictures"
        });
        m_categories->setItemIcons({
            "grid", "nord-category-apps", "file", "nord-category-music", "nord-category-videos", "image"
        });
    }

    struct Entry {
        ui::ContentTile* tile;
        std::string name;
        int category;
    };

    ui::ContentSection* m_apps = nullptr;
    ui::ContentSection* m_documents = nullptr;
    ui::ContentSection* m_music = nullptr;
    ui::ContentSection* m_videos = nullptr;
    ui::ContentSection* m_pictures = nullptr;
    std::shared_ptr<int> m_documentLifetime =
        std::make_shared<int>(0);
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
