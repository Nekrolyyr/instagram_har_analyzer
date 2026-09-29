"""Follower and following lists: /api/v1/friendships/{id}/followers|following/."""

from ...frames.model import Frame
from ..shapes import parse_user
from ..writer import DatasetWriter


def _users(frame: Frame, w: DatasetWriter):
    for obj in (frame.response or {}).get("users") or []:
        user_id = w.user(parse_user(obj), frame)
        if user_id:
            yield user_id


def extract_followers(frame: Frame, w: DatasetWriter) -> None:
    for user_id in _users(frame, w):
        w.follow(user_id, frame.target_id, "followers_list", frame)


def extract_following(frame: Frame, w: DatasetWriter) -> None:
    for user_id in _users(frame, w):
        w.follow(frame.target_id, user_id, "following_list", frame)
