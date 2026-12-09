import json


def helper(x):
    return json.dumps(x)


class Helper:
    @staticmethod
    def run():
        return helper(1)
