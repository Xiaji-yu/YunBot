"""AgentEngine 测试的公共替身：按序吐出预设回复的 ``FakeLLM`` 与定长向量的
``FakeEmbedding``。各 ``test_engine*.py`` 从这里导入。"""


class FakeLLM:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def chat(self, messages, tools=None, max_tokens=None):
        self.calls.append(
            {"messages": messages, "tools": tools, "max_tokens": max_tokens}
        )
        return self.responses.pop(0)


class FakeEmbedding:
    async def embed(self, text):
        return [1.0, float(len(text))]

    async def embed_many(self, texts, interactive: bool = False):
        return [[1.0, float(len(t))] for t in texts]
