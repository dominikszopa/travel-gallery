"""Overland Atlas on Railway (Infrastructure as Code).

One Caddy container built from ./Dockerfile serves the static page; the media directory is a
persistent volume mounted at /srv/media so photos survive redeploys and restarts.

    pip install -r requirements.txt   # provides railway_sdk
    railway config plan               # preview changes
    railway config apply              # apply them

Deploy code with `railway up`; sync media into the volume with scripts/deploy.sh.
"""
from railway_sdk import define_railway, project, service, volume

REGION = "europe-west4-drams3a"


@define_railway
def main(ctx=None):
    media = volume(
        "atlas-volume",
        region=REGION,
        sizeMB=5000,
        allowOnlineResize=True,
        alerts={"usage": {"80": {}, "95": {}, "100": {}}},
    )
    atlas = service(
        "atlas",
        replicas={REGION: 1},
        volumeMounts={"/srv/media": media},
        build={"builder": "DOCKERFILE", "dockerfilePath": "Dockerfile"},
        healthcheck="/",
        healthcheckTimeout=60,
        deploy={"restartPolicyType": "ON_FAILURE", "restartPolicyMaxRetries": 5},
    )
    return project("overland-atlas", resources=[atlas, media])
