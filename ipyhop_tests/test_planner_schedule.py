#!/usr/bin/env python
"""
File Description: unit testing for what the planner returns and keeps after planning
"""
from ipyhop import Actions, IPyHOP, Methods, MonteCarloExecutor, State
from ipyhop.actor import Actor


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


# an action that can never be executed
# parameters:
#   state: current state, not used
# returns: None, which means that the action is not applicable
# assumptions: none
# limitations: none
def a_impossible( state: State ) -> None:
    return None


# a failed search gives None, and an empty plan is only returned if there is nothing to do
# parameters: none
# returns: None
# assumptions: none
# limitations: atemporal only, the temporal blocks world tests check the same for temporal planning
def test_no_plan_is_none():
    actions: Actions = Actions()
    actions.declare_actions( [ a_impossible ] )
    planner: IPyHOP = IPyHOP( Methods(), actions )
    assert planner.plan( State( "empty" ), [ ] ) == [ ]
    assert planner.plan( State( "empty" ), [ ("a_impossible",) ] ) is None
    # the actor must not report success for a plan that was never found
    actor: Actor = Actor( planner, MonteCarloExecutor( actions ) )
    assert actor.complete_to_do( State( "empty" ), [ ("a_impossible",) ] ) is False
