def assistant_reply(content):
    return {"role": "assistant", "content": content}


def tool_reply(*calls):
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {"function": {"name": name, "arguments": arguments}}
            for name, arguments in calls
        ],
    }


def post_chat(client, message):
    response = client.post("/api/chat", json={"message": message})
    assert response.status_code == 200, response.text
    return response.json()
