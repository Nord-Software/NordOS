#pragma once

#include "core/system_request.h"
#include "core/system_response.h"
#include "core/system_event.h"
#include "core/system_transport.h"
#include "base/event_loop.h"

#include <chrono>
#include <functional>
#include <map>
#include <memory>
#include <optional>
#include <stdexcept>
#include <utility>

#include <sys/epoll.h>

namespace nord::shell {

class SystemClient final
{
public:
    using Completion =
        std::function<void(std::optional<SystemResponse>)>;

    using AudioCompletion =
        std::function<void(std::optional<AudioOutputState>)>;

    SystemClient(int fd, base::EventLoop& loop)
        : m_transport(fd), m_loop(loop)
    {
        m_watch = m_loop.watch(
            m_transport.fd(),
            EPOLLIN | EPOLLERR | EPOLLHUP | EPOLLRDHUP,
            [this](uint32_t events) {
                receive(events);
            });

        if (!m_watch)
            throw std::runtime_error(
                "Cannot monitor system API channel");
    }

    ~SystemClient()
    {
        m_lifetime.reset();
        stopDiscoveryTimer();
        stopPreferenceTimer();
        stopDocumentTimer();
        stopAudioTimer();
        stopStatus(m_battery);
        stopStatus(m_bluetooth);
        stopStatus(m_network);

        if (m_watch)
            m_loop.unwatch(m_watch);

        m_transport.close();
    }

    SystemClient(const SystemClient&) = delete;
    SystemClient& operator=(const SystemClient&) = delete;

    std::function<void()> onCatalogChanged;

    bool connected() const
    {
        return m_transport.fd() >= 0;
    }

    bool discover(Completion completion)
    {
        if (!canSubmit() || m_discoveryTimer)
            return false;

        const auto id = m_nextId++;

        m_discoveryTimer = m_loop.startTimer(
            std::chrono::seconds(10),
            false,
            [this]() {
                m_discoveryTimer = 0;
                disconnect();
            });

        if (!m_discoveryTimer)
            return false;

        m_discoveryId = id;

        if (!submit(
                id,
                SystemRequest::discover(id),
                std::move(completion))) {
            stopDiscoveryTimer();
            return false;
        }

        return true;
    }

    bool discoverDocuments(Completion completion)
    {
        if (!canSubmit() || m_documentsActive || !completion)
            return false;

        const auto id = m_nextId++;

        m_documentTimer = m_loop.startTimer(
            std::chrono::seconds(10),
            false,
            [this, id]() {
                m_documentTimer = 0;

                auto pending = m_pending.find(id);
                if (pending == m_pending.end())
                    return;

                auto completion = std::move(pending->second);

                // Retain the request ID to consume a late response.
                pending->second =
                    [](std::optional<SystemResponse>) {};

                m_loop.post(
                    [lifetime = std::weak_ptr<int>(m_lifetime),
                     completion = std::move(completion)]() mutable {
                        if (!lifetime.expired())
                            completion(std::nullopt);
                    });
            });

        if (!m_documentTimer)
            return false;

        m_documentsActive = true;
        m_documentId = id;

        if (!submit(
                id,
                SystemRequest::discoverDocuments(id),
                std::move(completion))) {
            stopDocumentTimer();
            return false;
        }

        return true;
    }

    bool launch(
        std::string_view application,
        Completion completion)
    {
        if (!canSubmit())
            return false;

        const auto id = m_nextId++;

        return submit(
            id,
            SystemRequest::launch(id, application),
            std::move(completion));
    }

    bool readDockPins(Completion completion)
    {
        if (!canSubmit() || m_preferenceTimer)
            return false;

        const auto id = m_nextId++;

        return submitPreference(
            id,
            SystemRequest::readDockPins(id),
            std::move(completion));
    }

    bool writeDockPins(
        const std::vector<std::string>& pins,
        Completion completion)
    {
        if (!canSubmit() || m_preferenceTimer)
            return false;

        const auto id = m_nextId++;

        return submitPreference(
            id,
            SystemRequest::writeDockPins(id, pins),
            std::move(completion));
    }

    bool readBatteryState(Completion completion)
    {
        return readStatus(m_battery, SystemRequest::readBatteryState,
            std::move(completion));
    }

    bool readBluetoothState(Completion completion)
    {
        return readStatus(m_bluetooth, SystemRequest::readBluetoothState,
            std::move(completion));
    }

    bool readNetworkState(Completion completion)
    {
        return readStatus(m_network, SystemRequest::readNetworkState,
            std::move(completion));
    }

    bool readAudioOutput(AudioCompletion completion)
    {
        if (!canSubmit() || m_audioId || !completion)
            return false;

        const auto id = m_nextId++;
        return submitAudio(
            id, SystemRequest::readAudioOutput(id), std::move(completion));
    }

    bool setAudioVolume(double volume, AudioCompletion completion)
    {
        if (!canSubmit() || m_audioId || !completion
            || !std::isfinite(volume) || volume < 0. || volume > 1.)
            return false;

        const auto id = m_nextId++;
        return submitAudio(
            id, SystemRequest::setAudioVolume(id, volume),
            std::move(completion));
    }

    bool setAudioMuted(bool muted, AudioCompletion completion)
    {
        if (!canSubmit() || m_audioId || !completion)
            return false;

        const auto id = m_nextId++;
        return submitAudio(
            id, SystemRequest::setAudioMuted(id, muted),
            std::move(completion));
    }

private:
    struct StatusRequest {
        int timer = 0;
        int64_t id = 0;
    };

    void stopStatus(StatusRequest& status)
    {
        if (status.timer)
            m_loop.stopTimer(std::exchange(status.timer, 0));
        status.id = 0;
    }

    bool readStatus(StatusRequest& status,
        std::string (*encode)(int64_t), Completion completion)
    {
        if (!canSubmit() || status.id || !completion)
            return false;

        const auto id = m_nextId++;

        status.timer = m_loop.startTimer(
            std::chrono::seconds(5), false,
            [this, id, &status]() {
                status.timer = 0;

                auto pending = m_pending.find(id);
                if (pending == m_pending.end())
                    return;

                // Keep one bounded slot until the late reply is consumed.
                // Other status reads and audio have independent deadlines.
                auto callback = std::move(pending->second);
                pending->second =
                    [](std::optional<SystemResponse>) {};

                m_loop.post(
                    [lifetime = std::weak_ptr<int>(m_lifetime),
                     callback = std::move(callback)]() mutable {
                        if (!lifetime.expired())
                            callback(std::nullopt);
                    });
            });

        if (!status.timer)
            return false;

        status.id = id;

        if (!submit(
                id,
                encode(id),
                std::move(completion))) {
            stopStatus(status);
            return false;
        }

        return true;
    }

    bool submitAudio(
        int64_t id, std::string packet, AudioCompletion completion)
    {
        m_audioTimer = m_loop.startTimer(
            std::chrono::seconds(16), false,
            [this, id]() {
                m_audioTimer = 0;
                auto pending = m_pending.find(id);

                if (pending == m_pending.end())
                    return;

                auto callback = std::move(pending->second);
                pending->second = [](std::optional<SystemResponse>) {};

                // Audio failure must not disconnect the Shell.
                m_loop.post(
                    [lifetime = std::weak_ptr<int>(m_lifetime),
                     callback = std::move(callback)]() mutable {
                        if (!lifetime.expired())
                            callback(std::nullopt);
                    });
            });

        if (!m_audioTimer)
            return false;

        m_audioId = id;

        if (!submit(id, std::move(packet),
                [completion = std::move(completion)](
                    std::optional<SystemResponse> response) {
                    completion(response
                        ? response->audioOutputState()
                        : std::nullopt);
                })) {
            stopAudioTimer();
            return false;
        }

        return true;
    }

    void stopAudioTimer()
    {
        if (m_audioTimer)
            m_loop.stopTimer(std::exchange(m_audioTimer, 0));

        m_audioId = 0;
    }

    bool submitPreference(
        int64_t id,
        std::string packet,
        Completion completion)
    {
        m_preferenceTimer = m_loop.startTimer(
            std::chrono::seconds(10),
            false,
            [this]() {
                m_preferenceTimer = 0;
                disconnect();
            });

        if (!m_preferenceTimer)
            return false;

        m_preferenceId = id;

        if (!submit(
                id,
                std::move(packet),
                std::move(completion))) {
            stopPreferenceTimer();
            return false;
        }

        return true;
    }

    void stopPreferenceTimer()
    {
        if (m_preferenceTimer)
            m_loop.stopTimer(
                std::exchange(m_preferenceTimer, 0));

        m_preferenceId = 0;
    }

    bool canSubmit() const
    {
        return connected()
            && m_nextId <= 2147483647
            && m_pending.size() < 36;
    }

    bool submit(
        int64_t id,
        std::string packet,
        Completion completion)
    {
        if (!completion)
            return false;

        m_pending.emplace(id, std::move(completion));

        if (!m_transport.send(packet)) {
            m_pending.erase(id);

            if (!connected())
                disconnect();

            return false;
        }

        return true;
    }

    void receive(uint32_t events)
    {
        // Bound work per event-loop dispatch.
        for (int i = 0; i < 8; ++i) {
            auto packet = m_transport.receive();

            if (packet.status ==
                SystemTransport::ReceiveStatus::Pending) {

                if (events & (EPOLLERR | EPOLLHUP | EPOLLRDHUP))
                    disconnect();

                return;
            }

            if (packet.status !=
                SystemTransport::ReceiveStatus::Ready) {
                disconnect();
                return;
            }

            if (auto event = decodeSystemEvent(packet.packet)) {
                if (*event == SystemEvent::ApplicationsChanged) {
                    m_loop.post(
                        [this,
                         lifetime = std::weak_ptr<int>(m_lifetime)] {
                            if (!lifetime.expired()
                                && connected()
                                && onCatalogChanged)
                                onCatalogChanged();
                        });

                    continue;
                }
            }

            auto response =
                SystemResponse::decode(packet.packet);

            if (!response) {
                disconnect();
                return;
            }

            auto pending = m_pending.find(response->id);

            if (pending == m_pending.end()) {
                disconnect();
                return;
            }

            if (response->id == m_discoveryId)
                stopDiscoveryTimer();

            if (response->id == m_preferenceId)
                stopPreferenceTimer();

            if (response->id == m_documentId)
                stopDocumentTimer();

            if (response->id == m_battery.id)
                stopStatus(m_battery);

            if (response->id == m_bluetooth.id)
                stopStatus(m_bluetooth);

            if (response->id == m_network.id)
                stopStatus(m_network);

            if (response->id == m_audioId)
                stopAudioTimer();

            auto completion = std::move(pending->second);
            m_pending.erase(pending);

            m_loop.post(
                [lifetime = std::weak_ptr<int>(m_lifetime),
                 completion = std::move(completion),
                 response = std::move(response)]() mutable {
                    if (!lifetime.expired())
                        completion(std::move(response));
                });
        }
    }

    void stopDiscoveryTimer()
    {
        if (m_discoveryTimer)
            m_loop.stopTimer(
                std::exchange(m_discoveryTimer, 0));

        m_discoveryId = 0;
    }

    void stopDocumentTimer()
    {
        if (m_documentTimer)
            m_loop.stopTimer(
                std::exchange(m_documentTimer, 0));

        m_documentId = 0;
        m_documentsActive = false;
    }

    void disconnect()
    {
        stopDiscoveryTimer();
        stopPreferenceTimer();
        stopDocumentTimer();
        stopAudioTimer();
        stopStatus(m_battery);
        stopStatus(m_bluetooth);
        stopStatus(m_network);
        if (m_watch)
            m_loop.unwatch(std::exchange(m_watch, 0));

        m_transport.close();

        auto pending = std::exchange(m_pending, {});

        for (auto& [id, completion] : pending) {
            m_loop.post(
                [lifetime = std::weak_ptr<int>(m_lifetime),
                 completion = std::move(completion)]() mutable {
                    if (!lifetime.expired())
                        completion(std::nullopt);
                });
        }
    }

    SystemTransport m_transport;
    base::EventLoop& m_loop;

    int m_watch = 0;
    int m_discoveryTimer = 0;
    int64_t m_discoveryId = 0;
    int m_preferenceTimer = 0;
    int64_t m_preferenceId = 0;
    int m_documentTimer = 0;
    int64_t m_documentId = 0;
    bool m_documentsActive = false;
    StatusRequest m_battery;
    StatusRequest m_bluetooth;
    StatusRequest m_network;
    int m_audioTimer = 0;
    int64_t m_audioId = 0;
    int64_t m_nextId = 1;

    std::shared_ptr<int> m_lifetime = std::make_shared<int>(0);
    std::map<int64_t, Completion> m_pending;
};

} // namespace nord::shell
