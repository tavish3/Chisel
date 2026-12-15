from typing import Any

from langgraph.graph import END, START, StateGraph

from app.graphs.live_interview.nodes import (
    await_candidate_turn,
    deliver_question,
    evaluate_turn_and_route,
    finalize_state,
    plan_session,
    route_after_delivery,
    route_after_evaluation,
)
from app.graphs.live_interview.state import LiveInterviewState


def build_live_interview_graph(checkpointer: Any = None) -> Any:
    """Compile live_interview_graph with optional LangGraph checkpointer."""
    builder = StateGraph(LiveInterviewState)
    builder.add_node("plan_session", plan_session)
    builder.add_node("deliver_question", deliver_question)
    builder.add_node("await_candidate_turn", await_candidate_turn)
    builder.add_node("evaluate_turn_and_route", evaluate_turn_and_route)
    builder.add_node("finalize_state", finalize_state)

    builder.add_edge(START, "plan_session")
    builder.add_edge("plan_session", "deliver_question")
    builder.add_conditional_edges(
        "deliver_question",
        route_after_delivery,
        {
            "finalize_state": "finalize_state",
            "await_candidate_turn": "await_candidate_turn",
        },
    )
    builder.add_edge("await_candidate_turn", "evaluate_turn_and_route")
    builder.add_conditional_edges(
        "evaluate_turn_and_route",
        route_after_evaluation,
        {
            "finalize_state": "finalize_state",
            "deliver_question": "deliver_question",
        },
    )
    builder.add_edge("finalize_state", END)
    return builder.compile(checkpointer=checkpointer)
