"""Определение задач для CrewAI crew."""

from __future__ import annotations

from crewai import Agent, Task


def create_tasks(agents: list[Agent]) -> list[Task]:
    """Создаёт последовательные задачи анализа и выполнения с подстановкой {query} и {chat_history}."""
    coordinator, executor = agents

    analyze_task = Task(
        description=(
            "Проанализируй запрос пользователя: «{query}».\n"
            "Контекст предыдущего диалога:\n{chat_history}\n"
            "Определи, какие данные и инструменты нужны для точного ответа, и составь краткий план."
        ),
        agent=coordinator,
        expected_output="Краткий план выполнения запроса и параметры вызова инструментов (если применимо).",
    )

    execute_task = Task(
        description=(
            "Выполни запрос пользователя: «{query}» (контекст диалога: {chat_history}), "
            "следуя подготовленному плану. Если у тебя есть подходящие инструменты, "
            "обязательно вызови их с точными параметрами и сформируй итоговый ответ для пользователя."
        ),
        agent=executor,
        context=[analyze_task],
        expected_output="Полный и точный ответ пользователю с результатами расчётов или выполнения задачи.",
    )

    return [analyze_task, execute_task]
