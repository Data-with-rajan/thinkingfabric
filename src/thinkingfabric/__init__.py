"""ThinkingFabric — reference CLI, Registry, Planner, and MCP-wrapping Runtime.

Implements the Phase 1 slice of the ThinkingFabric standard (see WHITEPAPER.md
and ROADMAP.md at the repo root): validating and rendering Capability
Contracts, a local Registry, a Planner that ranks candidates by computed
trust/cost, and a Runtime that executes MCP-wrapped capabilities for real
using the official `mcp` SDK.
"""

__version__ = "0.1.0"
