import argparse
import json
import sys

from .api import API_VERSION, UserAPI
from .native_authorizer import NativeAuthorizer
from . import permission_control


def main():
    parser = argparse.ArgumentParser(prog="nord-user-api")
    commands = parser.add_subparsers(
        dest="command", required=True
    )

    commands.add_parser("list")
    commands.add_parser("discover")
    # Host management only. No equivalent operation is added to app requests.
    permission_control.add_commands(commands.add_parser(
        "permissions", help="Manage persistent file and folder permissions"
    ))

    provision = commands.add_parser("provision")
    provision.add_argument("application")

    unprovision = commands.add_parser("unprovision")
    unprovision.add_argument("application")
    commands.add_parser("environments")
    commands.add_parser("request")

    info = commands.add_parser("info")
    info.add_argument("application")

    launch = commands.add_parser("launch")
    launch.add_argument("application")
    launch.add_argument("--document")
    launch.add_argument("--appliance", action="store_true")

    args = parser.parse_args()

    try:
        if args.command == "permissions":
            return permission_control.execute(args)
        if args.command == "request":
            request = json.load(sys.stdin)
        else:
            request = {
                "version": API_VERSION,
                "operation": {
                    "list": "applications.list",
                    "discover": "applications.discover",
                    "provision": "applications.provision",
                    "unprovision": "applications.unprovision",
                    "info": "applications.info",
                    "launch": "applications.launch",
                    "environments": "environments.list"
                }[args.command]
            }

            if args.command in (
                "info", "launch", "provision", "unprovision"
            ):
                request["application"] = args.application

            if args.command == "launch":
                request["document"] = args.document
                request["appliance"] = args.appliance

        result = UserAPI(
            authorizer=NativeAuthorizer()
        ).request(request)

        print(json.dumps({
            "version": API_VERSION,
            "ok": True,
            "result": result
        }, indent=2))

        if isinstance(result, dict):
            return int(result.get("exit_code", 0) != 0)

        return 0

    except Exception as error:
        print(json.dumps({
            "version": API_VERSION,
            "ok": False,
            "error": str(error)
        }, indent=2))

        return 1


if __name__ == "__main__":
    sys.exit(main())
