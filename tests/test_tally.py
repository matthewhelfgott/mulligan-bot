from engine.deal import Board, Hand
from engine.tally import HandResult, Result, Votes, summarize

# Sample votes: keep, mulligan.
THREAD = [(3, 4), (2, 5), (5, 1), (0, 7), (7, 0), (7, 0), (0, 7), (6, 1)]


def result(n, votes, size=7, on_play=True, board=Board.PRE, lands=2):
    return HandResult(Hand(board, n, size, on_play, ("Opt",) * 7), votes, lands)


def test_the_existing_thread():
    s = summarize([result(i, Votes(*v)) for i, v in enumerate(THREAD, 1)])
    assert (s.overall.hands, s.overall.keep, s.overall.mulligan) == (8, 4, 4)
    assert [r.hand.number for r in s.unanimous] == [4, 5, 6, 7]
    assert [r.hand.number for r in s.closest] == [1]


def test_split_and_no_votes():
    rs = [result(1, Votes(2, 2)), result(2, Votes(0, 0))]
    assert [r.result for r in rs] == [Result.SPLIT, Result.NO_VOTES]
    t = summarize(rs).overall
    assert (t.split, t.no_votes, t.voted) == (1, 1, 1)


def test_groups():
    s = summarize(
        [
            result(1, Votes(3, 0), size=7, on_play=True, lands=3),
            result(2, Votes(0, 3), size=5, on_play=False, lands=1),
            result(1, Votes(3, 1), size=6, on_play=False, board=Board.POST, lands=None),
        ]
    )
    assert list(s.by_board) == [Board.PRE, Board.POST]
    assert list(s.by_size) == [7, 6, 5] and s.by_size[5].mulligan == 1
    assert (s.by_play[True].keep, s.by_play[False].keep) == (1, 1)
    assert (s.by_board[Board.PRE].hands, s.by_board[Board.POST].hands) == (2, 1)
    assert list(s.by_lands) == [1, 3] and s.unknown_lands == 1


def test_one_vote_is_not_unanimous():
    assert summarize([result(1, Votes(1, 0))]).unanimous == []


def test_no_hands():
    s = summarize([])
    assert s.overall.hands == 0 and s.closest == [] and s.by_size == {}


def test_the_closest_votes_come_first_and_are_capped():
    votes = [(4, 2), (3, 3), (6, 0), (5, 4), (4, 3), (2, 1)]
    s = summarize([result(i, Votes(*v)) for i, v in enumerate(votes, 1)])
    assert [r.hand.number for r in s.closest] == [2, 4, 5]
