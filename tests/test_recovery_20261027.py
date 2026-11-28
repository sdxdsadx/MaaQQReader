from types import SimpleNamespace

from qqreader.maa import RecoResult
from qqreader.reward.nav import find_watch_entry
from qqreader.tasks.ad import _external_browse_required


class Client:
    def __init__(self):
        self.frames = iter([
            [("玩游戏领赠币", (70, 131, 145, 30)), ("游戏任意充值领赠币", (70, 241, 190, 30))],
            [("看小视频领好礼", (69, 619, 160, 30)), ("立即观看", (545, 620, 98, 30))],
        ])
        self.swipes = []

    def screencap(self):
        return next(self.frames)

    def recognize(self, _kind, _params, frame):
        return RecoResult("OCR", True, detail={"all": [
            {"text": text, "box": list(box), "score": 0.99} for text, box in frame
        ]})

    def swipe(self, *args):
        self.swipes.append(args)


def test_game_section_searches_toward_video_card():
    client = Client()
    result = find_watch_entry(client, settle_seconds=0)
    assert result[0] == "立即观看"
    assert client.swipes[0][1:4:2] == (400, 1100)


def test_external_browse_ad_stops_without_retry():
    def context(texts):
        return SimpleNamespace(observation=SimpleNamespace(ocr_texts=texts))
    frame = ["点击后浏览30秒，可获得奖励", "进入详情页或第三方应用", "了解详情"]
    assert _external_browse_required(context(frame)).satisfied
    assert _external_browse_required(context(["点击后，看30秒可获得奖励"])).satisfied
    assert not _external_browse_required(context(["观看30秒获得奖励"])).satisfied
