"""Keep existing unittest names and commands across feature modules."""
import unittest

from cases_native_execution import ExecutionCases
from cases_native_geometry import GeometryCases
from cases_native_helpers import HelpersCases
from cases_native_interface import InterfaceCases
from cases_native_provenance import ProvenanceCases
from cases_native_scheduling import SchedulingCases
from cases_native_security import SecurityCases
from cases_native_services import ServicesCases


class LoggerTests(
    ExecutionCases,
    GeometryCases,
    HelpersCases,
    InterfaceCases,
    ProvenanceCases,
    SchedulingCases,
    SecurityCases,
    ServicesCases,
    unittest.TestCase,
):
    pass


if __name__ == "__main__":
    unittest.main()
