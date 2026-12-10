"""Zero-dependency local full-stack gateway for AI Ecosystem Radar."""

from radar_agent.gateway.server import create_app
from radar_agent.gateway.service import RadarGatewayEngine

__all__ = ["RadarGatewayEngine", "create_app"]
