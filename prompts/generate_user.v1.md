+++
name = "generate_user"
version = 1
inputs = ["question", "as_of", "timezone", "week_starts", "assumptions"]
+++
Today is {{ as_of }}. The time zone is {{ timezone }}. Weeks start on {{ week_starts }}.
{% if assumptions %}
Already assumed, don't repeat these:
{% for assumption in assumptions %}
- {{ assumption }}
{% endfor %}
{% endif %}

Question: {{ question }}
