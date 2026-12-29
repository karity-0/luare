"""Keep existing unittest names and commands across feature modules."""
import unittest

from cases_isolated_execution import ExecutionCases
from cases_isolated_geometry import GeometryCases
from cases_isolated_helpers import HelpersCases
from cases_isolated_interface import InterfaceCases
from cases_isolated_provenance import ProvenanceCases
from cases_isolated_scheduling import SchedulingCases
from cases_isolated_security import SecurityCases
from cases_isolated_services import ServicesCases


class IsolationTests(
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


if __name__=='__main__':
    unittest.main()
