"""Contact discovery pipeline and demo data seeder."""

from hr_email_finder.pipeline.demo_data import seed_demo_data
from hr_email_finder.pipeline.discovery import DiscoveryPipeline

__all__ = ["DiscoveryPipeline", "seed_demo_data"]
