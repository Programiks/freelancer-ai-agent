"""Client for the official Freelancer.com REST API."""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import httpx

API_BASE = "https://www.freelancer.com/api"
SITE = "https://www.freelancer.com"


class FreelancerError(RuntimeError):
    pass


@dataclass
class Project:
    id: int
    title: str
    description: str
    url: str
    type: str  # fixed | hourly
    currency_code: str
    currency_sign: str
    exchange_rate: float  # 1 unit of the currency = exchange_rate USD
    budget_min: float | None
    budget_max: float | None
    bid_count: int
    bid_avg: float | None
    time_submitted: int
    skills: list[str] = field(default_factory=list)
    payment_verified: bool | None = None
    owner_country: str | None = None

    @property
    def budget_max_usd(self) -> float | None:
        top = self.budget_max or self.budget_min
        return top * self.exchange_rate if top else None

    def budget_text(self) -> str:
        def fmt(x: float) -> str:
            return f"{x:,.0f}".replace(",", " ")

        lo, hi = self.budget_min, self.budget_max
        if lo and hi and lo != hi:
            amount = f"{self.currency_sign}{fmt(lo)}–{fmt(hi)}"
        elif lo or hi:
            amount = f"{self.currency_sign}{fmt(lo or hi)}"
        else:
            amount = "бюджет не вказано"
        suffix = "/год" if self.type == "hourly" else ""
        text = f"{amount}{suffix} {self.currency_code}"
        usd = self.budget_max_usd
        if usd and self.currency_code != "USD":
            text += f" (≈ ${fmt(usd)})"
        return text

    @classmethod
    def from_api(cls, p: dict, users: dict | None = None) -> "Project":
        cur = p.get("currency") or {}
        budget = p.get("budget") or {}
        stats = p.get("bid_stats") or {}
        owner = (users or {}).get(str(p.get("owner_id"))) or {}
        status = owner.get("status") or {}
        location = owner.get("location") or {}
        return cls(
            id=int(p["id"]),
            title=p.get("title") or "",
            description=p.get("description") or p.get("preview_description") or "",
            url=f"{SITE}/projects/{p.get('seo_url') or p['id']}",
            type=p.get("type") or "fixed",
            currency_code=cur.get("code") or "USD",
            currency_sign=cur.get("sign") or "$",
            exchange_rate=float(cur.get("exchange_rate") or 1),
            budget_min=budget.get("minimum"),
            budget_max=budget.get("maximum"),
            bid_count=int(stats.get("bid_count") or 0),
            bid_avg=stats.get("bid_avg"),
            time_submitted=int(p.get("time_submitted") or time.time()),
            skills=[j.get("name", "") for j in p.get("jobs") or []],
            payment_verified=status.get("payment_verified"),
            owner_country=(location.get("country") or {}).get("name"),
        )


class FreelancerClient:
    def __init__(self, token: str):
        self._http = httpx.Client(
            base_url=API_BASE,
            headers={"freelancer-oauth-v1": token, "User-Agent": "personal-job-digest"},
            timeout=30,
        )

    def _request(self, method: str, path: str, **kwargs) -> dict:
        try:
            resp = self._http.request(method, path, **kwargs)
            data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise FreelancerError(f"Freelancer API is unavailable: {exc}") from exc
        if resp.status_code >= 400 or data.get("status") != "success":
            msg = data.get("message") or resp.text[:300]
            code = data.get("error_code") or resp.status_code
            raise FreelancerError(f"{code}: {msg}")
        return data.get("result") or {}

    def my_bids(self, user_id: int, since: int) -> list[dict]:
        """My bids since `since` (including the ones placed on the website), newest first, with project data."""
        data = self._request(
            "GET",
            "/projects/0.1/bids/",
            params={"bidders[]": user_id, "from_time": since, "limit": 100, "project_details": "true"},
        )
        projects = data.get("projects") or {}
        return [{**b, "project": projects.get(str(b["project_id"])) or {}} for b in data.get("bids") or []]

    # --- messages with clients ---
    def threads(self, limit: int = 20) -> list[dict]:
        """Recent conversations (newest first), each with its last message in thread["message"]."""
        result = self._request(
            "GET", "/messages/0.1/threads/", params={"limit": limit, "last_message": "true", "thread_details": "true"}
        )
        return result.get("threads") or []

    def thread_messages(self, thread_id: int, limit: int = 30) -> list[dict]:
        """Messages of one conversation, oldest first."""
        result = self._request("GET", "/messages/0.1/messages/", params={"threads[]": thread_id, "limit": limit})
        return sorted(result.get("messages") or [], key=lambda m: m["id"])

    def send_message(self, thread_id: int, text: str) -> dict:
        return self._request("POST", f"/messages/0.1/threads/{thread_id}/messages/", data={"message": text})

    def user_names(self, ids: list[int]) -> dict[int, str]:
        if not ids:
            return {}
        result = self._request("GET", "/users/0.1/users/", params=[("users[]", i) for i in ids])
        return {
            int(uid): u.get("public_name") or u.get("display_name") or u.get("username") or str(uid)
            for uid, u in (result.get("users") or {}).items()
        }

    def membership(self) -> dict:
        """The plan: bid_limit (max bids) and time_bid_refreshed (seconds until one bid comes back)."""
        me = self._request("GET", "/users/0.1/self/", params={"membership_details": "true"})
        return me.get("membership_package") or {}

    def get_self(self) -> dict:
        """Profile of the token owner, including skills (jobs)."""
        return self._request("GET", "/users/0.1/self/", params={"jobs": "true"})

    def active_projects(self, job_ids: list[int], limit: int = 50, pages: int = 1) -> list[Project]:
        out: list[Project] = []
        for page in range(pages):
            params: list[tuple[str, str | int]] = [("jobs[]", j) for j in job_ids]
            params += [
                ("limit", limit),
                ("offset", page * limit),
                ("full_description", "true"),
                ("job_details", "true"),
                ("user_details", "true"),
                ("user_status", "true"),
                ("user_country_details", "true"),
            ]
            result = self._request("GET", "/projects/0.1/projects/active/", params=params)
            users = result.get("users") or {}
            chunk = [Project.from_api(p, users) for p in result.get("projects") or []]
            out += chunk
            if len(chunk) < limit:
                break
        return out

    def place_bid(self, project_id: int, bidder_id: int, amount: float, period: int, description: str) -> dict:
        """Places a real bid. The bot calls it only after the owner presses "Send"."""
        return self._request(
            "POST",
            "/projects/0.1/bids/",
            json={
                "project_id": project_id,
                "bidder_id": bidder_id,
                "amount": amount,
                "period": period,
                "milestone_percentage": 100,
                "description": description,
            },
        )

    def get_project(self, project_id: int) -> Project:
        result = self._request(
            "GET",
            f"/projects/0.1/projects/{project_id}/",
            params={"full_description": "true", "job_details": "true"},
        )
        return Project.from_api(result)
