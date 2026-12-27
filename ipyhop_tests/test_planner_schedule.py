#!/usr/bin/env python
"""
File Description: unit testing for the schedule the planner keeps after planning
"""
from ipyhop import Actions, IPyHOP, Methods, State


# times kept from an earlier plan are cleared when planning starts again
# parameters: none
# returns: None
# assumptions: none
# limitations: uses an atemporal problem, assert_valid_plan in the button maze tests checks the times of temporal plans
def test_schedule_dict_is_cleared():
    planner: IPyHOP = IPyHOP( Methods(), Actions() )
    assert planner.schedule_dict is None
    planner.schedule_dict = { 0: 0, 1: 5 }
    planner.plan( State( "empty" ), [ ] )
    assert planner.schedule_dict is None
