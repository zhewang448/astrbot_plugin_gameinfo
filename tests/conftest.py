import sys
from pathlib import Path
from types import ModuleType


def _module(name: str) -> ModuleType:
    module = ModuleType(name)
    sys.modules[name] = module
    return module


astrbot = _module("astrbot")
api = _module("astrbot.api")
event = _module("astrbot.api.event")
components = _module("astrbot.api.message_components")
star = _module("astrbot.api.star")
core = _module("astrbot.core")
config = _module("astrbot.core.config")
astrbot_config = _module("astrbot.core.config.astrbot_config")
utils = _module("astrbot.core.utils")
session = _module("astrbot.core.utils.session_waiter")

astrbot.api = api
astrbot.core = core
api.event = event
api.message_components = components
api.star = star
core.config = config
core.utils = utils
config.astrbot_config = astrbot_config
utils.session_waiter = session


class DummyLogger:
    def __getattr__(self, _name):
        return lambda *_args, **_kwargs: None


class DummyPermissionType:
    ADMIN = "admin"


class DummyFilter:
    PermissionType = DummyPermissionType

    @staticmethod
    def command(*_args, **_kwargs):
        return lambda function: function

    @staticmethod
    def permission_type(*_args, **_kwargs):
        return lambda function: function


class DummyEvent:
    pass


class DummyStar:
    def __init__(self, context):
        self.context = context


class DummyStarTools:
    @staticmethod
    def get_data_dir(_plugin_name):
        return Path("/tmp/astrbot-plugin-gameinfo-tests")


class DummyConfig(dict):
    pass


class DummyPlain:
    def __init__(self, text):
        self.text = text


class DummyImage:
    @staticmethod
    def fromFileSystem(path):
        return path


event.filter = DummyFilter()
event.AstrMessageEvent = DummyEvent
components.Plain = DummyPlain
components.Image = DummyImage
star.Context = object
star.Star = DummyStar
star.StarTools = DummyStarTools
star.register = lambda *_args, **_kwargs: lambda cls: cls
astrbot_config.AstrBotConfig = DummyConfig
session.SessionController = object
session.SessionFilter = object
session.session_waiter = lambda *_args, **_kwargs: lambda function: function
api.logger = DummyLogger()
