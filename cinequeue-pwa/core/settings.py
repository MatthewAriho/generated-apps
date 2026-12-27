"""App settings persistence — JSON file backed."""

import os

from .store import read_json, write_json


class Settings:
    _data = {}
    _path = None

    @classmethod
    def init(cls, config_dir=None):
        if config_dir is None:
            config_dir = os.path.expanduser('~')
        cls._path = os.path.join(config_dir, 'cinequeue.json')

    @classmethod
    def _file(cls):
        if cls._path is None:
            cls.init()
        return cls._path

    @classmethod
    def load(cls):
        # A damaged file is set aside, not overwritten with nothing at the next save.
        cls._data = read_json(cls._file(), {})
        return cls._data

    @classmethod
    def save(cls, updates):
        cls._data.update(updates)
        try:
            write_json(cls._file(), cls._data)
            return True
        except Exception:
            return False

    @classmethod
    def get(cls, key, default=''):
        val = cls._data.get(key)
        if val is None:
            return default
        return val
