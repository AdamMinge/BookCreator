"""Approving the look of everyone and everything in a book through the HTTP API, as the Characters and
Places & things steps do, after the story and the pages are made and before the pictures."""


def approve_looks(http, wait, ok, base):
    """Make, choose and approve a look for each character, place and thing of the book at `base`."""

    def first(target):
        return ok(http.get(f"{base}/candidates", params={"target": target}))["candidates"][0]["id"]

    spec = ok(http.get(base))["spec"]
    for kind in ("characters", "places"):
        for subject in spec[kind]:
            mine, design = f"{base}/{kind}/{subject['id']}", f"design/{subject['id']}"
            ok(http.post(f"{mine}/designs"))
            wait()
            chosen = first(design)
            ok(http.post(f"{base}/select", json={"target": design, "candidate_id": chosen}))
            if kind == "characters":
                ok(http.post(f"{mine}/views", json={"canonical_candidate_id": chosen}))
                wait()
                for role in ("face", "body", "three_quarter"):
                    target = f"view/{subject['id']}/{role}"
                    ok(http.post(f"{base}/select", json={"target": target, "candidate_id": first(target)}))
            ok(http.post(f"{mine}/approve"))
    return spec
