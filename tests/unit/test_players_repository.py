import os

import pytest

from app.exceptions import CannotFriendSelfError, FriendCodeNotFoundError, FriendNotFoundError


def test_register_device_token_stores_the_endpoint_arn(players_repository, dynamodb_resource):
    players_repository.register_device_token("alice", "device-token-1", "sandbox")

    table = dynamodb_resource.Table(os.environ["TABLE_NAME"])
    item = table.get_item(Key={"PK": "PROFILE#alice", "SK": "DEVICE#device-token-1"})["Item"]
    assert item["environment"] == "sandbox"
    assert item["endpoint_arn"].startswith("arn:aws:sns:")


def test_register_device_token_sandbox_and_production_use_different_platform_applications(
    players_repository, dynamodb_resource
):
    players_repository.register_device_token("alice", "sandbox-token", "sandbox")
    players_repository.register_device_token("alice", "production-token", "production")

    table = dynamodb_resource.Table(os.environ["TABLE_NAME"])
    sandbox_item = table.get_item(Key={"PK": "PROFILE#alice", "SK": "DEVICE#sandbox-token"})["Item"]
    production_item = table.get_item(Key={"PK": "PROFILE#alice", "SK": "DEVICE#production-token"})[
        "Item"
    ]

    # Each environment must actually be routed to its own platform
    # application, not both silently landing on the same one.
    assert "APNS_SANDBOX" in sandbox_item["endpoint_arn"]
    assert "APNS_SANDBOX" not in production_item["endpoint_arn"]


def test_register_device_token_is_idempotent_for_the_same_token(players_repository):
    # The OS commonly hands the app "a fresh token" on every launch that's
    # actually identical to the last one - this must not error or drift.
    players_repository.register_device_token("alice", "device-token-1", "sandbox")
    players_repository.register_device_token(
        "alice", "device-token-1", "sandbox"
    )  # should not raise


def test_list_device_endpoints_returns_every_registered_device(players_repository):
    players_repository.register_device_token("alice", "sandbox-token", "sandbox")
    players_repository.register_device_token("alice", "production-token", "production")

    devices = players_repository.list_device_endpoints("alice")

    assert {d["environment"] for d in devices} == {"sandbox", "production"}
    assert all(d["endpoint_arn"].startswith("arn:aws:sns:") for d in devices)


def test_list_device_endpoints_empty_for_a_player_with_none_registered(players_repository):
    assert players_repository.list_device_endpoints("nobody") == []


def test_register_device_token_unknown_environment_raises(players_repository):
    with pytest.raises(ValueError):
        players_repository.register_device_token("alice", "device-token-1", "carrier-pigeon")


def test_get_or_create_friend_code_is_stable(players_repository):
    code1 = players_repository.get_or_create_friend_code("alice")
    code2 = players_repository.get_or_create_friend_code("alice")

    assert code1 == code2
    assert len(code1) == 6


def test_different_players_get_different_codes(players_repository):
    alice_code = players_repository.get_or_create_friend_code("alice")
    bob_code = players_repository.get_or_create_friend_code("bob")

    assert alice_code != bob_code


def test_regenerate_friend_code_returns_a_different_code(players_repository):
    old_code = players_repository.get_or_create_friend_code("alice")

    new_code = players_repository.regenerate_friend_code("alice")

    assert new_code != old_code
    assert players_repository.get_or_create_friend_code("alice") == new_code


def test_regenerate_friend_code_invalidates_the_old_code(players_repository):
    old_code = players_repository.get_or_create_friend_code("alice")
    players_repository.regenerate_friend_code("alice")

    with pytest.raises(FriendCodeNotFoundError):
        players_repository.add_friend("bob", old_code, nickname="Alice")


def test_regenerate_friend_code_new_code_is_redeemable(players_repository):
    new_code = players_repository.regenerate_friend_code("alice")

    friend = players_repository.add_friend("bob", new_code, nickname="Alice")

    assert friend.player_id == "alice"


def test_regenerate_friend_code_does_not_affect_existing_friendships(players_repository):
    old_code = players_repository.get_or_create_friend_code("alice")
    players_repository.add_friend("bob", old_code, nickname="Alice")

    # Alice regenerates her code (e.g. bob turned out to be a spammer using
    # someone else's leaked copy of it) - her existing friendship with bob,
    # already keyed by player_id, is untouched either way.
    players_repository.regenerate_friend_code("alice")

    assert [f.player_id for f in players_repository.list_friends("bob")] == ["alice"]
    assert [f.player_id for f in players_repository.list_friends("alice")] == ["bob"]


def test_regenerate_friend_code_without_a_prior_code(players_repository):
    # Never called get_or_create_friend_code first - regenerate should still
    # just issue a fresh one rather than erroring.
    code = players_repository.regenerate_friend_code("alice")

    assert len(code) == 6
    assert players_repository.get_or_create_friend_code("alice") == code


def test_add_friend_creates_a_mutual_friendship(players_repository):
    alice_code = players_repository.get_or_create_friend_code("alice")

    friend = players_repository.add_friend("bob", alice_code, nickname="Alice")

    assert friend.player_id == "alice"
    assert friend.nickname == "Alice"

    # One redemption is the whole handshake - alice is friends with bob too,
    # without alice doing anything herself.
    alice_friends = players_repository.list_friends("alice")
    assert [f.player_id for f in alice_friends] == ["bob"]
    # Bob chose his own nickname for alice; alice never chose one for bob,
    # so hers starts unset rather than defaulting to something dishonest.
    assert alice_friends[0].nickname is None

    bob_friends = players_repository.list_friends("bob")
    assert [f.player_id for f in bob_friends] == ["alice"]
    assert bob_friends[0].nickname == "Alice"


def test_add_friend_unknown_code_raises(players_repository):
    with pytest.raises(FriendCodeNotFoundError):
        players_repository.add_friend("bob", "ZZZZZZ", nickname="Nobody")


def test_add_friend_cannot_friend_self(players_repository):
    own_code = players_repository.get_or_create_friend_code("alice")

    with pytest.raises(CannotFriendSelfError):
        players_repository.add_friend("alice", own_code, nickname="Me")


def test_add_friend_redeeming_twice_does_not_clobber_their_nickname(players_repository):
    alice_code = players_repository.get_or_create_friend_code("alice")
    players_repository.add_friend("bob", alice_code, nickname="Alice")

    # Alice renames bob for herself before bob's code is ever redeemed again.
    players_repository.rename_friend("alice", "bob", "Bobby")

    # Bob's friend row for himself gets redeemed again (e.g. a double-tap) -
    # this must not reset the nickname alice already chose.
    players_repository.add_friend("bob", alice_code, nickname="Alice")

    alice_friends = players_repository.list_friends("alice")
    assert alice_friends[0].nickname == "Bobby"


def test_list_friends_is_alphabetical_by_nickname(players_repository):
    zoe_code = players_repository.get_or_create_friend_code("zoe")
    amy_code = players_repository.get_or_create_friend_code("amy")
    players_repository.add_friend("me", zoe_code, nickname="Zoe")
    players_repository.add_friend("me", amy_code, nickname="Amy")

    friends = players_repository.list_friends("me")

    assert [f.nickname for f in friends] == ["Amy", "Zoe"]


def test_rename_friend_only_affects_that_players_own_list(players_repository):
    alice_code = players_repository.get_or_create_friend_code("alice")
    players_repository.add_friend("bob", alice_code, nickname="Alice")

    players_repository.rename_friend("bob", "alice", "Ali")

    assert players_repository.list_friends("bob")[0].nickname == "Ali"
    # alice's own copy of the friendship is untouched by bob renaming his.
    assert players_repository.list_friends("alice")[0].nickname is None


def test_rename_friend_unknown_friendship_raises(players_repository):
    with pytest.raises(FriendNotFoundError):
        players_repository.rename_friend("bob", "nobody", "Whoever")


def test_remove_friend_is_mutual(players_repository):
    alice_code = players_repository.get_or_create_friend_code("alice")
    players_repository.add_friend("bob", alice_code, nickname="Alice")

    players_repository.remove_friend("bob", "alice")

    # Bob removed alice - the friendship ends for both sides, not just his.
    assert players_repository.list_friends("bob") == []
    assert players_repository.list_friends("alice") == []


def test_remove_friend_already_gone_is_a_no_op(players_repository):
    players_repository.remove_friend("bob", "nobody")  # should not raise


def test_get_equipped_theme_defaults_to_classic(players_repository):
    assert players_repository.get_equipped_theme("alice") == "classic"


def test_set_equipped_theme_is_reflected_by_get(players_repository):
    players_repository.set_equipped_theme("alice", "safari")

    assert players_repository.get_equipped_theme("alice") == "safari"


def test_set_equipped_theme_only_affects_that_player(players_repository):
    players_repository.set_equipped_theme("alice", "cosmic")

    assert players_repository.get_equipped_theme("bob") == "classic"


def test_get_equipped_win_effect_defaults_to_confetti(players_repository):
    assert players_repository.get_equipped_win_effect("alice") == "confetti"


def test_set_equipped_win_effect_is_reflected_by_get(players_repository):
    players_repository.set_equipped_win_effect("alice", "fireworks")

    assert players_repository.get_equipped_win_effect("alice") == "fireworks"


def test_set_equipped_win_effect_only_affects_that_player(players_repository):
    players_repository.set_equipped_win_effect("alice", "streamers")

    assert players_repository.get_equipped_win_effect("bob") == "confetti"


def test_get_equipped_flourish_defaults_to_none(players_repository):
    assert players_repository.get_equipped_flourish("alice") == "none"


def test_set_equipped_flourish_is_reflected_by_get(players_repository):
    players_repository.set_equipped_flourish("alice", "crown")

    assert players_repository.get_equipped_flourish("alice") == "crown"


def test_set_equipped_flourish_only_affects_that_player(players_repository):
    players_repository.set_equipped_flourish("alice", "star")

    assert players_repository.get_equipped_flourish("bob") == "none"
