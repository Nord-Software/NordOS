#include "core/system_request.h"
#include "core/system_response.h"

#include <cstdlib>
#include <iostream>

using namespace nord::shell;
using nord::base::json::Value;

void require(bool condition)
{
    if (!condition) {
        std::cerr << "System protocol assertion failed\n";
        std::exit(1);
    }
}

int main()
{
    auto discovery = Value::parse(SystemRequest::discover(1));

    require(discovery.has_value());
    require((*discovery)["id"].toInt() == 1);
    require((*discovery)["request"]["operation"].toString()
        == "applications.discover");

    auto launch = Value::parse(
        SystemRequest::launch(2, "org.nord.Write"));

    require(launch.has_value());
    require((*launch)["request"]["application"].toString()
        == "org.nord.Write");

    for (const auto* invalid : {
        "", "../write", "/usr/bin/write", "write --help"
    }) {
        bool rejected = false;

        try {
            SystemRequest::launch(3, invalid);
        } catch (const std::invalid_argument&) {
            rejected = true;
        }

        require(rejected);
    }

    auto success = SystemResponse::decode(
        R"({"version":1,"id":1,"ok":true,"result":[]})");

    require(success.has_value());
    require(success->id == 1);
    require(success->ok);
    require(success->result.isArray());

    auto failure = SystemResponse::decode(
        R"({"version":1,"id":2,"ok":false,"error":"Denied"})");

    require(failure.has_value());
    require(!failure->ok);
    require(failure->error == "Denied");

    for (const auto* invalid : {
        "",
        "{}",
        "[]",
        R"({"version":2,"id":1,"ok":true,"result":[]})",
        R"({"version":1,"id":0,"ok":true,"result":[]})",
        R"({"version":1,"id":1.5,"ok":true,"result":[]})",
        R"({"version":1,"id":true,"ok":true,"result":[]})",
        R"({"version":1,"id":1,"ok":1,"result":[]})",
        R"({"version":1,"id":1,"ok":true,"error":"Denied"})",
        R"({"version":1,"id":1,"ok":false,"result":[]})",
        R"({"version":1,"id":1,"ok":false,"error":""})"
    }) {
        require(!SystemResponse::decode(invalid).has_value());
    }

    std::cout << "PASS: NordShell system API protocol\n";
}
