"""A stand-in for the MelView cloud, for the tests and for trying the integration out.

Run it with `python -m tests.fake_melview` to serve it on http://localhost:8765/api/.
"""

from __future__ import annotations

import json
from typing import Any

EMAIL = "lingling@example.com"
PASSWORD = "always-wonder"


class FakeMelView:
    """One account with a zoned ducted unit and a Lossnay."""

    def __init__(self) -> None:
        self.password = PASSWORD
        self.signed_in = False
        self.logins = 0
        # Every request made, and what to answer instead of working normally:
        # path -> HTTP status, or "commands" for only those that change something.
        self.requests: list[str] = []
        self.broken: dict[str, int] = {}
        self.commands: list[str] = []
        # When true the cloud echoes a command but the unit never acts on it.
        self.ignore_commands = False
        self.state: dict[str, Any] = {
            "id": "7",
            "power": 1,
            "setmode": 3,
            "automode": 0,
            "setfan": 3,
            "settemp": "20",
            "roomtemp": "24",
            "outdoortemp": "31",
            "fault": "",
            "error": "ok",
        }
        self.zones = {1: 1, 2: 1, 3: 0}
        self.names = {1: "หลิงหลิง", 2: "Orm", 3: "Tofu"}

    def handle(self, path: str, body: dict[str, Any] | None) -> tuple[int, Any]:
        """Answer one request with (HTTP status, JSON)."""
        self.requests.append(path)
        kind = "commands" if body and body.get("commands") else path
        if kind in self.broken:
            return self.broken[kind], None
        if path == "login.aspx":
            self.logins += 1
            good = body["user"] == EMAIL and body["pass"] == self.password
            self.signed_in = good
            return 200, {"id": 42 if good else 0}
        if not self.signed_in:
            return 503, None
        if path == "rooms.aspx":
            return 200, [
                {
                    "buildingid": "1",
                    "building": "Omu&Co",
                    "units": [
                        {"room": "Kwong Pastry", "unitid": "7", "power": "on"},
                        {"room": "Lossnay", "unitid": "8", "type": "ERV"},
                    ],
                }
            ]
        assert str(body["unitid"]) == "7"
        if path == "unitcapabilities.aspx":
            return 200, {
                "id": 7,
                "unitname": "Kwong Pastry",
                "unittype": "ATA",
                "fanstage": 3,
                "hasautofan": 1,
                "hasautomode": 1,
                "hasdrymode": 1,
                "max": {
                    "1": {"min": 10, "max": 31},
                    "3": {"min": 16, "max": 31},
                    "8": {"min": 16, "max": 31},
                },
                "zones": [{"zoneid": z, "name": n} for z, n in self.names.items()],
            }
        assert path == "unitcommand.aspx"
        assert body["v"] == 4
        answer = self._answer()
        if commands := body.get("commands"):
            self.commands.append(commands)
            before = dict(self.state), dict(self.zones)
            for command in commands.split(","):
                self._apply(command)
            answer = self._answer()
            if self.ignore_commands:
                self.state, self.zones = before
        return 200, answer

    def _apply(self, command: str) -> None:
        code, value = command[:2], command[2:]
        if code[0] == "Z":
            self.zones[int(code[1])] = int(value)
        else:
            key = {"PW": "power", "MD": "setmode", "FS": "setfan", "TS": "settemp"}
            self.state[key[code]] = value if code == "TS" else int(value)

    def _answer(self) -> dict[str, Any]:
        return self.state | {
            "zones": [
                {"zoneid": z, "status": s, "name": self.names[z]}
                for z, s in self.zones.items()
            ]
        }


def main() -> None:
    """Serve the fake, checking the session cookie as the real service does."""
    from aiohttp import web

    fake = FakeMelView()

    async def handler(request: web.Request) -> web.Response:
        path = request.match_info["path"]
        text = await request.text()
        if path != "login.aspx" and request.cookies.get("auth") != "fiona":
            return web.Response(status=503, text="The service is unavailable.")
        status, data = fake.handle(path, json.loads(text) if text else None)
        if status != 200:
            return web.Response(status=status, text="The service is unavailable.")
        response = web.json_response(data)
        if path == "login.aspx" and data["id"]:
            response.set_cookie("auth", "fiona", path="/")
        return response

    app = web.Application()
    app.router.add_route("*", "/api/{path}", handler)
    web.run_app(app, host="localhost", port=8765)


if __name__ == "__main__":
    main()
