#include <base/event_loop.h>
#include <ui/application.h>
#include <ui/window.h>
#include <ui/layout.h>
#include <ui/label.h>
#include <ui/dialog_window.h>
#include <ui/keys.h>
#include <ui/file_chooser.h>

#include <filesystem>
#include <iostream>
#include <memory>
#include <string>

namespace ui = nord::ui;


static std::string jsonQuote(const std::string& value)
{
    const char* hex = "0123456789abcdef";
    std::string result = "\"";

    for (unsigned char c : value) {
        switch (c) {
        case '"': result += "\\\""; break;
        case '\\': result += "\\\\"; break;
        case '\b': result += "\\b"; break;
        case '\f': result += "\\f"; break;
        case '\n': result += "\\n"; break;
        case '\r': result += "\\r"; break;
        case '\t': result += "\\t"; break;
        default:
            if (c < 0x20) {
                result += "\\u00";
                result += hex[c >> 4];
                result += hex[c & 0x0f];
            } else {
                result += static_cast<char>(c);
            }
        }
    }

    result += '"';
    return result;
}

int main(int argc, char** argv)
{
    if (argc != 5)
        return 2;

    const std::string application = argv[1];
    const std::string operation = argv[2];
    const std::string directory = argv[3];
    const std::string filename = argv[4];

    const bool installing =
        operation == "applications.install";

    const bool publishing =
        operation == "applications.publish";

    const bool administrative =
        installing || publishing;

    const bool discovering =
        operation == "applications.discover";

    const bool exporting =
        operation == "documents.export_text";

    const bool deleting =
        operation == "documents.delete";

    const bool sharing =
        operation == "resources.share";

    const bool capability =
        operation == "capabilities.request";

    const bool directoryReadCapability =
        capability && filename == "directory; read; once";

    const bool writableCapability =
        capability &&
        filename.find("; write;") != std::string::npos;

    const bool synchronizedCapability =
        writableCapability && directory == "documents.sync";

    const bool persistentCapability =
        synchronizedCapability &&
        filename == "file; write; persistent";

    const bool importCapability =
        capability && directory == "documents.import";

    if (!administrative && !exporting && !sharing &&
        !capability && operation != "documents.folders" &&
        !deleting && !discovering)
        return 2;

    ui::Application app(argc, argv);

    app.setApplicationId("org.nordos.permissions");

    ui::Window window;

    window.setTitle(
        administrative
            ? "Application installation"
            : "User Space permission"
    );
    window.setAlwaysOnTop(true);
    window.setSkipTaskbar(true);

    bool allowed = false;
    bool persistentApproved = false;
    std::string selectedPath;
    int decision = 1;

    auto content = std::make_unique<ui::Column>();

    content->setMargins({20, 20, 20, 20});
    content->setSpacing(12);

    const ui::LayoutHints fill{.fillWidth = true};

    auto* heading = content->addChild<ui::Label>();
    heading->setWeight(600);
    heading->setFontSize(17);
    heading->setWrap(true);
    heading->setLayoutHints(fill);

    auto* requester = content->addChild<ui::Label>(
        (administrative
            ? "Application: "
            : "Requesting application: ") + application
    );

    requester->setWrap(true);
    requester->setLayoutHints(fill);

    auto* explanation = content->addChild<ui::Label>();
    explanation->setWrap(true);
    explanation->setLayoutHints(fill);

    if (installing) {
        heading->setText("Install this application?");
        explanation->setText(
            "The package will be installed into the protected "
            "NordOS Application Space."
        );
    } else if (publishing) {
        heading->setText("Make this application available?");
        explanation->setText(
            "The application will become available through "
            "the NordOS application catalog."
        );
    } else if (discovering) {
        heading->setText("Allow application discovery?");
        explanation->setText(
            "The requesting application wants to view "
            "and search your installed applications."
        );
    } else if (sharing) {
        heading->setText("Share this file?");
        explanation->setText("Choose how this application may access your file.");
    } else if (exporting) {
        heading->setText("Allow document export?");
        explanation->setText("The application wants to create a copy "
                             "of a document in your personal files.");
    } else if (deleting) {
        heading->setText("Delete this document?");
        explanation->setText(
            "The application wants to permanently delete "
            "a document from your personal files."
        );
    } else if (operation == "documents.folders") {
        heading->setText("Allow directory access?");
        explanation->setText("The application wants to list folders "
                             "in your personal files.");
    } else if (directoryReadCapability) {
        heading->setText("Allow folder access?");
        explanation->setText(
            "The application wants to read a folder you select."
        );
    } else if (writableCapability) {
        if (synchronizedCapability) {
            heading->setText("Allow document synchronization?");
            explanation->setText(
                "The application wants to edit a temporary working copy "
                "and synchronize saved changes to the original document."
            );
        } else {
            heading->setText("Allow document editing?");
            explanation->setText(
                "The application wants to edit a temporary working copy "
                "of a file you select."
            );
        }
    } else if (capability) {
        heading->setText("Allow file access?");
        explanation->setText(
            "The application wants to read a file you select."
        );
    }

    auto* location = content->addChild<ui::Label>(
        administrative
            ? directory
            : capability
                ? "Capability: " + directory
                : "Location: " + directory
    );

    location->setWrap(true);
    location->setLayoutHints(fill);

    if (administrative || exporting || sharing ||
        capability || deleting) {
        auto* name = content->addChild<ui::Label>(
            administrative
                ? filename
                : capability
                    ? "Requested access: " + filename
                    : "Document: " + filename
        );

        name->setWrap(true);
        name->setLayoutHints(fill);
    }

    auto* note = content->addChild<ui::Label>(
        sharing
            ? "Share once is read-only until the application closes. "
              "Connections persist until revoked."
            : synchronizedCapability
                ? "Saved changes are synchronized to the original document. "
                  "Remaining changes in the working copy are saved when the application closes."
                : importCapability
                    ? "The application gets a separate session copy. "
                      "Access to the original ends when copying finishes."
                    : writableCapability
                        ? "The application can edit a temporary working copy. "
                          "An explicit Save can update the original document."
                        : capability
                            ? "Read-only access ends when the application closes."
                            : "This permission applies only to this request."
    );

    if (deleting) {
        note->setText(
            "This removes the original document from User Space. "
            "It will not be moved to Trash."
        );
    }

    if (discovering) {
        note->setText(
            "Allow once for this request, or always allow future "
            "application discovery until permission is revoked. "
            "Neither option authorizes installation, removal or execution."
        );
    }

    if (administrative) {
        note->setText(
            "This decision applies only to the displayed transaction. "
            "Installation does not grant access to personal files."
        );
    }

    note->setWrap(true);
    note->setLayoutHints(fill);

    auto* actions = content->addChild<ui::Row>();

    actions->setSpacing(10);

    auto* deny = actions->addChild<ui::DialogButton>(
        administrative ? "Cancel" : "Don't allow"
    );

    auto* allow = actions->addChild<ui::DialogButton>(
        installing
            ? "Install"
            : publishing
            ? "Publish"
            : deleting
            ? "Delete permanently"
            : synchronizedCapability
            ? "Allow synchronization once"
            : (importCapability
                ? "Import copy"
                : (writableCapability
                    ? "Allow editing once"
                    : (sharing ? "Share once" : "Allow once"))),
        true
    );

    deny->onClicked = [&] {
        app.quit(1);
    };

    allow->onClicked = [&] {
        allowed = true;
        decision = 0;
        app.quit(0);
    };

    if (discovering) {
        auto* always = actions->addChild<ui::DialogButton>(
            "Always allow"
        );

        always->onClicked = [&] {
            allowed = true;
            decision = 7;
            app.quit(7);
        };
    }

    if (persistentCapability) {
        auto* persistent = content->addChild<ui::DialogButton>(
            "Allow future synchronization"
        );

        persistent->onClicked = [&] {
            persistentApproved = true;
            allowed = true;
            decision = 0;
            app.quit(0);
        };

        note->setText(
            "Allow once to edit a temporary copy during this session, "
            "or allow future synchronization to make the document "
            "available whenever this application opens. "
            "The application never receives the original file."
        );
    }

    if (sharing) {
        auto addConnectionChoice = [&](const std::string& label, int code) {
            auto* button = content->addChild<ui::DialogButton>(label);

            button->onClicked = [&, code] {
                decision = code;
                app.quit(code);
            };
        };

        addConnectionChoice("Connect file — read only", 3);
        addConnectionChoice("Connect file — read and write", 4);
        addConnectionChoice("Connect containing folder — read only", 5);
        addConnectionChoice("Connect containing folder — read and write", 6);
    }

    window.onCloseRequested = [&] {
        app.quit(1);
    };

    window.addShortcut(
        ui::NoModifier,
        ui::key::Escape,
        [&] { app.quit(1); }
    );

    window.setContentView(std::move(content));
    window.resize({administrative ? 560.0 : 460.0, 0.0});
    window.setFitsContentHeight(true);

    const auto showPermission = [&] {
        window.show();
        deny->setFocus();
        window.activate();
    };

    // There is no mapped permission window to parent the initial picker to.
    ui::FileChooser chooser;
    if (capability) {
        chooser.setMode(
            directoryReadCapability
                ? ui::FileChooser::Mode::OpenFolder
                : ui::FileChooser::Mode::OpenFile
        );

        const std::string action =
            importCapability ? "import"
            : (writableCapability ? "edit" : "read");

        chooser.setTitle(
            directoryReadCapability
                ? "Choose a folder for " + application + " to read"
                : "Choose a file for " + application + " to " + action
        );
        chooser.onAccepted = [&](const auto& paths, const auto&) {
            if (paths.size() != 1) {
                app.quit(1);
                return;
            }

            const std::filesystem::path file(paths.front());
            if (!file.is_absolute() || !file.has_filename() ||
                paths.front().find('\0') != std::string::npos) {
                app.quit(1);
                return;
            }

            selectedPath = paths.front();
            const std::string name = "“" + file.filename().string() + "”";
            if (directoryReadCapability)
                heading->setText(
                    "Allow this app to read the contents of " + name + " once?"
                );
            else if (importCapability)
                heading->setText("Import a copy of " + name + "?");
            else if (synchronizedCapability)
                heading->setText("Allow changes to " + name + " to be saved back?");
            else
                heading->setText("Allow this app to " + action + " " + name + " once?");

            explanation->setText(
                (directoryReadCapability
                    ? "Selected folder: "
                    : "Selected file: ")
                + selectedPath
            );
            showPermission();
        };
        chooser.onRejected = [&] { app.quit(1); };
        app.loop().post([&chooser] { chooser.open(); });
    } else {
        showPermission();
    }

    const int result = app.run();

    if (capability) {
        if (!allowed || result != 0 || selectedPath.empty())
            return 1;

        std::cout
            << "{\"version\":1,\"approved\":true,\"path\":"
            << jsonQuote(selectedPath);

        if (persistentCapability)
            std::cout << ",\"duration\":"
                      << jsonQuote(
                          persistentApproved ? "persistent" : "once"
                      );

        std::cout << "}\n";

        std::cout.flush();
        return 0;
    }



    if (discovering && allowed && result == 7 && decision == 7)
        return 7;

    if (sharing)
        return decision;

    return allowed && result == 0 ? 0 : 1;
}
