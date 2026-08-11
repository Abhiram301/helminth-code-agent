
def check_stop_condition(
    provider: str,
    api_key: str,
    messages: list,
    stop_condition: str,
    custom_url: str = "",
) -> bool:
    """
    Asks the provider's default model if the stop condition is met.
    Returns True if YES, False if NO.
    """
    from .config import PROVIDERS
    
    info = PROVIDERS.get(provider, {})
    model = info.get("default_model", "")
    if not model:
        # Fallback if no default model available
        return False
        
    check_messages = list(messages)
    check_messages.append({
        "role": "user",
        "content": f"Given the conversation so far, has this condition been met: '{stop_condition}'? Answer only YES or NO."
    })
    
    # Run the stream, accumulating text
    answer = ""
    for event in stream_chat(
        provider=provider,
        api_key=api_key,
        model=model,
        messages=check_messages,
        tools=[],  # No tools for this check
        custom_url=custom_url,
    ):
        if event.get("type") == "token":
            answer += event.get("text", "")
            
    # Parse the answer
    answer = answer.strip().upper()
    # E.g. "YES", "YES.", "YES I think so", just look for YES vs NO
    if answer.startswith("YES"):
        return True
    return False
