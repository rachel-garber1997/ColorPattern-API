import pytest

from app.exceptions import CannotFriendSelfError, FriendCodeNotFoundError, FriendNotFoundError


def test_get_or_create_friend_code_is_stable(players_repository):
    code1 = players_repository.get_or_create_friend_code("alice")
    code2 = players_repository.get_or_create_friend_code("alice")

    assert code1 == code2
    assert len(code1) == 6


def test_different_players_get_different_codes(players_repository):
    alice_code = players_repository.get_or_create_friend_code("alice")
    bob_code = players_repository.get_or_create_friend_code("bob")

    assert alice_code != bob_code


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


def test_remove_friend_is_unilateral(players_repository):
    alice_code = players_repository.get_or_create_friend_code("alice")
    players_repository.add_friend("bob", alice_code, nickname="Alice")

    players_repository.remove_friend("bob", "alice")

    assert players_repository.list_friends("bob") == []
    # alice never removed bob - he's still on her list.
    assert [f.player_id for f in players_repository.list_friends("alice")] == ["bob"]


def test_remove_friend_already_gone_is_a_no_op(players_repository):
    players_repository.remove_friend("bob", "nobody")  # should not raise
