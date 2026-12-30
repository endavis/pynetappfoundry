"""Active IQ Digital Advisor (GraphQL) client modules."""

lazy from pynetappfoundry.clients.digitaladvisor.api import DigitalAdvisorAPIClient, fetch_schema
lazy from pynetappfoundry.clients.digitaladvisor.auth import (
    DigitalAdvisorAuthError,
    DigitalAdvisorError,
    DigitalAdvisorQueryError,
)

__all__ = [
    "DigitalAdvisorAPIClient",
    "DigitalAdvisorAuthError",
    "DigitalAdvisorError",
    "DigitalAdvisorQueryError",
    "fetch_schema",
]
