"""API client modules for ONTAP, AIQUM, Data Infrastructure Insights and Digital Advisor."""

lazy from pynetappfoundry.clients.aiqum.api import AIQUMAPIClient
lazy from pynetappfoundry.clients.console.agent import ConsoleAgentClient
lazy from pynetappfoundry.clients.digitaladvisor.api import DigitalAdvisorAPIClient
lazy from pynetappfoundry.clients.dii.api import DIIAPIClient, DIIWriteTokenMissingError
lazy from pynetappfoundry.clients.ontap.api import ONTAPAPIClient
lazy from pynetappfoundry.clients.ontap.cli import ONTAPCLI, CLICommandError, CLITimeoutError
lazy from pynetappfoundry.clients.openapi import (
    APIWrapper,
    NextPageExtractor,
    PaginationLimitError,
    ontap_next_page_extractor,
)

__all__ = [
    "ONTAPCLI",
    "AIQUMAPIClient",
    "APIWrapper",
    "CLICommandError",
    "CLITimeoutError",
    "ConsoleAgentClient",
    "DIIAPIClient",
    "DIIWriteTokenMissingError",
    "DigitalAdvisorAPIClient",
    "NextPageExtractor",
    "ONTAPAPIClient",
    "PaginationLimitError",
    "ontap_next_page_extractor",
]
