#pragma once

#include "base/json.h"

#include <cstdint>
#include <stdexcept>
#include <string>
#include <string_view>

namespace nord::shell {

class SystemRequest final
{
public:
    static std::string discover(int64_t id)
    {
        return encode(id, base::json::Value::object({
            {"version", 1},
            {"operation", "applications.discover"}
        }));
    }

    static std::string launch(
        int64_t id, std::string_view application)
    {
        constexpr std::string_view allowed =
            "abcdefghijklmnopqrstuvwxyz"
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
            "0123456789._-";

        if (application.empty()
            || application.size() > 128
            || application.front() == '.'
            || application.front() == '_'
            || application.front() == '-'
            || application.find_first_not_of(allowed)
                != std::string_view::npos)
            throw std::invalid_argument(
                "Invalid application identifier");

        return encode(id, base::json::Value::object({
            {"version", 1},
            {"operation", "applications.launch"},
            {"application", application}
        }));
    }

private:
    static std::string encode(
        int64_t id, base::json::Value request)
    {
        if (id < 1 || id > 2147483647)
            throw std::invalid_argument(
                "Invalid system request identifier");

        return base::json::Value::object({
            {"id", id},
            {"request", std::move(request)}
        }).serialize();
    }
};

} // namespace nord::shell
