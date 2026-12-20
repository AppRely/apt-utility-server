import logging

from rest_framework.exceptions import ValidationError

from . import data_service_adapters as adapters

logger = logging.getLogger(__name__)
MAX_DATA_TOOL_CALLS = 5


DATA_TOOLS = [
    {
        "name": "get_project_object_count",
        "description": "Count active objects in an APT project.",
        "input_schema": {
            "type": "object",
            "properties": {"project_id": {"type": "integer", "minimum": 1}},
            "required": ["project_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_unique_ids",
        "description": "Retrieve one object's trajectory and linking information.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "minimum": 1},
                "object_id": {"type": "integer", "minimum": 0},
                "start_frame": {"type": "integer", "minimum": 0},
                "end_frame": {"type": "integer", "minimum": 0},
            },
            "required": ["project_id", "object_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "find_trajectory_gaps",
        "description": "Find missing-frame gaps for one object.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "minimum": 1},
                "object_id": {"type": "integer", "minimum": 0},
                "min_gap": {"type": "integer", "minimum": 2, "default": 2},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
            },
            "required": ["project_id", "object_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "find_project_trajectory_gaps",
        "description": "Find missing-frame gaps across a project.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "minimum": 1},
                "min_gap": {"type": "integer", "minimum": 2},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            },
            "required": ["project_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_trajectory_lengths",
        "description": "List active trajectories by frame-span length.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "minimum": 1},
                "ordering": {"type": "string", "enum": ["length_desc", "length_asc"]},
                "min_length": {"type": "integer", "minimum": 1},
                "max_length": {"type": "integer", "minimum": 1},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            },
            "required": ["project_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_next_link_candidates",
        "description": "Find candidate trajectories following an object.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "minimum": 1},
                "object_id": {"type": "integer", "minimum": 0},
                "frame_window": {"type": "integer", "minimum": 1, "maximum": 100},
                "max_distance": {"type": "number", "minimum": 0, "maximum": 10000},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            },
            "required": ["project_id", "object_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_trajectory_clip_suggestions",
        "description": "Suggest unusual movement intervals without modifying data.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "minimum": 1},
                "object_id": {"type": "integer", "minimum": 0},
                "start_frame": {"type": "integer", "minimum": 0},
                "end_frame": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20},
            },
            "required": ["project_id", "object_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_trajectory_info",
        "description": "Get one object's lifecycle information at a frame.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "minimum": 1},
                "object_id": {"type": "integer", "minimum": 0},
                "frame": {"type": "integer", "minimum": 0},
            },
            "required": ["project_id", "object_id", "frame"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_frame_info",
        "description": "Retrieve active objects at a frame.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "minimum": 1},
                "frame": {"type": "integer", "minimum": 0},
                "object_id": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            },
            "required": ["project_id", "frame"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_frame_objects",
        "description": "Retrieve object data across a bounded frame range.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "minimum": 1},
                "start_frame": {"type": "integer", "minimum": 0},
                "end_frame": {"type": "integer", "minimum": 0},
                "object_id": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            },
            "required": ["project_id", "start_frame", "end_frame"],
            "additionalProperties": False,
        },
    },
]

TOOL_FUNCTIONS = {
    name: getattr(adapters, name)
    for name in (
        "get_project_object_count",
        "get_unique_ids",
        "find_trajectory_gaps",
        "find_project_trajectory_gaps",
        "get_trajectory_lengths",
        "get_next_link_candidates",
        "get_trajectory_clip_suggestions",
        "get_trajectory_info",
        "get_frame_info",
        "get_frame_objects",
    )
}


def execute_data_tool(name, arguments, *, call_count=0):
    if call_count >= MAX_DATA_TOOL_CALLS:
        return {"success": False, "error": "DATA tool-call limit reached."}
    function = TOOL_FUNCTIONS.get(name)
    if function is None:
        return {"success": False, "error": "Unknown DATA tool."}
    if not isinstance(arguments, dict):
        return {"success": False, "error": "Tool arguments must be an object."}
    try:
        result = function(**arguments)
        return {"success": True, "data": result}
    except (ValidationError, ValueError, TypeError) as error:
        logger.info("DATA tool validation failed | tool=%s", name)
        return {"success": False, "error": str(error)}
    except Exception:
        logger.exception("DATA tool failed | tool=%s", name)
        return {"success": False, "error": "DATA tool execution failed."}
