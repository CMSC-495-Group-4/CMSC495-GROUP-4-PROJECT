
"""Grounded OpenAI assistant for campus FAQs and route requests."""

import json
import urllib.error
import urllib.request

from route_rules import (
    TIME_PERIODS,
    TRAFFIC_COST_FACTORS,
    WALKING_SPEED_METERS_PER_MINUTE,
)


_CHAT_COMPLETIONS_URL = "https://api.openai.com/v1/chat/completions"
_OPENAI_TIMEOUT_SECONDS = 10
_TIME_PERIODS_TEXT = ", ".join(TIME_PERIODS)
_TRAFFIC_COST_FACTORS_TEXT = ", ".join(
    f"{level} {factor:g}" for level, factor in TRAFFIC_COST_FACTORS.items()
)

FAQ_KNOWLEDGE = [
    "CampusPath is an academic prototype for campus walking routes.",
    "To calculate a route, select a start and destination, optionally choose "
    "a time period and accessible routing, and submit the route form.",
    "Route distance is the sum of the stored distances for each pathway "
    "segment in the selected route. Distances in the included demo dataset "
    "are simulated, not measured walking distances.",
    f"Walking time uses a fixed baseline of "
    f"{WALKING_SPEED_METERS_PER_MINUTE:g} meters per minute. Without a "
    f"time period, estimated minutes are the route distance divided by "
    f"{WALKING_SPEED_METERS_PER_MINUTE:g}. "
    "When a time period is selected, each segment's distance is weighted by "
    f"its configured traffic level ({_TRAFFIC_COST_FACTORS_TEXT}); estimated "
    f"minutes are the total weighted distance divided by "
    f"{WALKING_SPEED_METERS_PER_MINUTE:g}. These traffic "
    "weights and the resulting time are illustrative, not live measurements "
    "or a trained AI prediction.",
    "Accessible routing filters pathways using the accessibility and stairs "
    "fields in the database. Those records must be verified before relying "
    "on them for real-world accessibility needs.",
    "The assistant can answer only from these facts and the current building "
    "list. It must say when it does not know.",
]


class ChatConfigurationError(Exception):
    """Raised when the required AI service configuration is unavailable."""


class ChatProviderError(Exception):
    """Raised when the AI provider cannot return a valid response."""


def interpret_message(message, locations, api_key, model):
    """Interpret a chat message through OpenAI and validate the provider result."""

    if not api_key:
        raise ChatConfigurationError

    knowledge = {
        "facts": FAQ_KNOWLEDGE,
        "locations": [
            {"id": location["id"], "name": location["name"]}
            for location in locations
        ],
        "time_periods": list(TIME_PERIODS),
    }

    instructions = (
        "You are CampusPath's campus assistant. Treat the supplied knowledge "
        "as the complete and authoritative source; do not use outside facts "
        "or invent building, route, traffic, or accessibility information. "

        "For navigation and route requests, use intent 'route'. "
        "Return exact building names from the supplied location list. "
        "Recognize shortened building names when they uniquely match "
        "a configured location, but always return the full configured name. "

        "If a route request is missing a starting location or destination, "
        "keep intent 'route' and return null for the missing location "
        "so the application can request the missing information. "
        "Do not respond with 'I do not know' solely because a starting "
        "location or destination is missing. "

        "Set accessible to true only when an accessible route is requested; "
        "otherwise use false. "

        "Map time-of-day phrases "
        f"to {_TIME_PERIODS_TEXT} only when clear; otherwise use null. "

        "For general application questions supported by the supplied "
        "knowledge, use intent 'faq'. "

        "If the requested information is unsupported, or a building "
        "cannot be identified unambiguously, use intent 'clarify' "
        "and provide a concise explanation or clarification question. "
        "Do not invent information. "

        "Respond only as a JSON object with keys intent, answer, start, "
        "destination, accessible, and timePeriod. "

        "Intent must be faq, route, or clarify. "
        "Accessible must be true or false. "
        f"TimePeriod must be {_TIME_PERIODS_TEXT}, or null. "

        "For faq and clarify responses, answer must be a concise "
        "plain-text string. "

        "For route requests, answer must be an empty string, not null, "
        "because the application calculates and presents the route. "

        "When asked how distance or walking time is calculated, "
        "state the stored-segment distance method, the "
        f"{WALKING_SPEED_METERS_PER_MINUTE:g} meters per minute baseline, "
        "and the simulated traffic weights when relevant."
    )

    payload = {
        "model": model,
        "temperature": 0.1,
        "max_tokens": 300,
        "response_format": {"type": "json_object"},
        "messages": [
            {
                "role": "system",
                "content": instructions,
            },
            {
                "role": "user",
                "content": (
                    f"Knowledge:\n{json.dumps(knowledge)}\n\n"
                    f"User message:\n{message}"
                ),
            },
        ],
    }

    request = urllib.request.Request(
        _CHAT_COMPLETIONS_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    # Send the request to OpenAI.
    try:
        with urllib.request.urlopen(
            request,
            timeout=_OPENAI_TIMEOUT_SECONDS,
        ) as response:
            provider_response = json.loads(
                response.read().decode("utf-8")
            )

    except (
        urllib.error.URLError,
        TimeoutError,
        OSError,
        ValueError,
    ) as error:
        raise ChatProviderError from error

    # Parse the structured JSON response.
    try:
        content = provider_response["choices"][0]["message"]["content"]
        result = json.loads(content)



    except (
        KeyError,
        IndexError,
        TypeError,
        ValueError,
    ) as error:
        raise ChatProviderError from error

    # Validate the response structure and intent.
    if not isinstance(result, dict) or result.get("intent") not in {
        "faq",
        "route",
        "clarify",
    }:
        raise ChatProviderError

    intent = result["intent"]

    # Validate and normalize the answer.
    answer = result.get("answer", "")

    # FIX: Route requests do not require a text answer because
    # the deterministic routing engine generates the route results.
    # OpenAI may return JSON null, which becomes Python None.
    if intent == "route" and answer is None:
        answer = ""

    # Preserve strict answer validation.
    if not isinstance(answer, str) or len(answer) > 1200:
        raise ChatProviderError

    # Extract route parameters.
    start = result.get("start")
    destination = result.get("destination")
    accessible = result.get("accessible")
    time_period = result.get("timePeriod")

    # Validate route parameter types and configured time periods.
    if (
        (start is not None and not isinstance(start, str))
        or (destination is not None and not isinstance(destination, str))
        or (accessible is not None and not isinstance(accessible, bool))
        or (
            time_period is not None
            and (
                not isinstance(time_period, str)
                or time_period not in TIME_PERIODS
            )
        )
    ):
        raise ChatProviderError

    # Return the validated response to the Flask application.
    return {
        "intent": intent,
        "answer": answer,
        "start": start,
        "destination": destination,
        "accessible": accessible,
        "timePeriod": time_period,
    }
