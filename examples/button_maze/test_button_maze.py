#!/usr/bin/env python
"""
File Description: unit testing for temporal blocks world domain
"""
from typing import Collection, Dict, List, Optional, Tuple

from itertools import product

from networkx import descendants
import pytest
from ordered_set import OrderedSet

from examples.button_maze.button_maze_actions import Button, ButtonMazeReferenceChronicle, ButtonMazeRigidRelations, \
    ButtonMazeValueChronicle, Location, MoveCall, Patient, PressButtonCall, StabilizeCall, temporal_actions_instance
from examples.button_maze.button_maze_methods import temporal_methods_instance
from ipyhop import (ChronicleInterface, IPyHOP, ObjectVarChange, ObjectVarPersistence, TemporalGoal, TemporalNetwork)

CI = ChronicleInterface()


# whether what a node added can no longer be undone, because the node is the root, a started action or an effect of one
# parameters:
#   planner: planner after _prepare_repair or plan_repair
#   node_id: id of a node that owns an assertion
# returns: True if it is protected
# assumptions: none
# limitations: what other nodes added and has already happened is protected as well, but not recognized here
def is_protected(planner: IPyHOP, node_id: int) -> bool:
    nodes = planner.sol_tree.nodes
    if nodes[ node_id ][ "type" ] == "TSA":
        node_id = next( planner.sol_tree.predecessors( node_id ) )
    return node_id == 0 or nodes[ node_id ].get( "started", False )


def make_button_maze_chronicle_pair(
        t_ordered: List[ int ],
        t_unordered: List[ int ],
        changes: Dict[ str, List[ ObjectVarChange ] ],
        persistences: Dict[ str, List[ ObjectVarPersistence ] ],
        temporal_network: TemporalNetwork,
        domain_objects: Dict[ str, Collection ],
        rigid_relations: ButtonMazeRigidRelations,
) -> Tuple[ ButtonMazeReferenceChronicle, ButtonMazeValueChronicle ]:
    ref_chron, val_chron = CI.make_chronicle_pair(
            ButtonMazeReferenceChronicle, ButtonMazeValueChronicle, t_ordered, t_unordered, changes, persistences,
            temporal_network, domain_objects, rigid_relations

    )
    return ref_chron, val_chron


# checks that every goal holds and that no assertions in the planner's final chronicle contradict each other
# assertions are checked at the times the schedule gives to their time points
# parameters:
#   planner: planner that has just finished planning, its state is the final reference chronicle
#   value_chronicle: value chronicle that was given to the planner
#   goal_lst: goals that were given to the planner, as (time point, predicate, *args, bool)
# returns: nothing, raises AssertionError on the first problem found
# assumptions: planning succeeded, anything never asserted is False
# limitations: only checks the one schedule used for the plan, not every schedule the constraints allow
#              does not check that actions follow the rules of the maze, see assert_plan_executable
def assert_chronicle_valid(planner: IPyHOP, value_chronicle: ButtonMazeValueChronicle, goal_lst: List):
    reference_chronicle = planner.state
    stn: TemporalNetwork = value_chronicle.temporal_network
    time_of: Dict[ int, int ] = stn.assign_values_to_time_points()

    # the schedule respects every temporal constraint
    assert all( stn.t_min <= t <= stn.t_max for t in time_of.values() )
    for u, v in stn.min_stn.edges:
        _, _, bounds = stn.find_edge( u, v )
        assert bounds[ "min_delta_t" ] <= time_of[ u ] - time_of[ v ] <= bounds[ "max_delta_t" ], (u, v, bounds)

    # assertions in effect, as (time, (predicate, *args), bool) and (start, end, (predicate, *args), bool)
    changes = {
        (time_of[ x[ 0 ] ], x[ 1:-1 ], x[ -1 ])
        for k, v in value_chronicle.changes.items() for x in v[ :reference_chronicle.changes[ k ] ]
    }
    persistences = {
        (time_of[ x[ 0 ] ], time_of[ x[ 1 ] ], x[ 2:-1 ], x[ -1 ])
        for k, v in value_chronicle.persistences.items() for x in v[ :reference_chronicle.persistences[ k ] ]
    }

    # value as of the latest change, anything never asserted is False
    def value_at(t, fact):
        return max( ((t_c, val) for t_c, f, val in changes if f == fact and t_c <= t), default=(t, False) )[ 1 ]

    # change vs change
    for t, fact, val in changes:
        assert (t, fact, not val) not in changes, f"{fact} is changed to both True and False at {t}"
    for start, end, fact, val in persistences:
        assert start <= end, f"persistence of {fact} ends before it starts"
        # persistence vs change
        assert value_at( start, fact ) == val, f"{fact} is not {val} at {start} when its persistence starts"
        for t, f, v in changes:
            assert not (f == fact and v != val and start <= t <= end), f"{fact} must stay {val} but changes at {t}"
        # persistence vs persistence
        for s, e, f, v in persistences:
            assert not (f == fact and v != val and s <= end and start <= e), f"{fact} must be both True and False"
    # goals
    for t, *fact, val in goal_lst:
        assert value_at( time_of[ t ], tuple( fact ) ) == val, f"goal {fact} is not met at {time_of[ t ]}"


# replays the plan against the rules of the maze, starting from what the chronicle says at the current time point
# parameters:
#   sol_plan: scheduled plan, as (action name, times, *args), with only the actions still to be started
#   reference_chronicle: how much of value_chronicle was in effect when planning started
#   value_chronicle: facts, temporal network and maze layout
#   current_time_point: label of the time point planning started from, nothing in the plan may start before it
# returns: nothing, raises AssertionError on the first problem found
# assumptions: there is one agent, a stable patient stays stable, anything never asserted is False
#              the chronicle does not say a fact is both True and False at the same time
#              the chronicle includes the effects still to come of actions that have already started
# limitations: requires every patient with a stabilization limit to be stabilized, even if that was not a goal
#              does not check goals to be at a location, see assert_chronicle_valid
def assert_plan_executable(
        sol_plan: List, reference_chronicle: ButtonMazeReferenceChronicle, value_chronicle: ButtonMazeValueChronicle,
        current_time_point: int,
):
    rigid_relations: ButtonMazeRigidRelations = value_chronicle.rigid_relations
    time_of: Dict[ int, int ] = value_chronicle.temporal_network.assign_values_to_time_points()
    current_time: int = time_of[ current_time_point ]
    # stabilization limits are measured from here
    first_time: int = time_of[ reference_chronicle.t_ordered[ 0 ] ]

    # changes the chronicle already contains, as (time, *args, bool)
    def known_changes(predicate: str) -> List[ Tuple ]:
        change_lst = value_chronicle.changes[ predicate ][ :reference_chronicle.changes[ predicate ] ]
        return [ (time_of[ x[ 0 ] ], *x[ 2: ]) for x in change_lst ]

    # when each gate opens and closes, as (time, is open), from the chronicle and from the button presses in the plan
    gate_changes: Dict = { }
    for t, gate, is_open in known_changes( "is_open" ):
        gate_changes.setdefault( gate, [ ] ).append( (t, is_open) )
    for name, times, *args in sol_plan:
        if name == "press_button":
            _, t_open, _, t_closed = times
            for gate in rigid_relations.opens[ args[ 0 ] ]:
                gate_changes.setdefault( gate, [ ] ).extend( [ (t_open, True), (t_closed, False) ] )

    # value as of the latest change
    def gate_is_open(gate, t: int) -> bool:
        past_changes = [ x for x in gate_changes.get( gate, [ ] ) if x[ 0 ] <= t ]
        return max( past_changes, key=lambda x: x[ 0 ], default=(t, False) )[ 1 ]

    # when the agent arrives at each location
    arrivals: List[ Tuple[ int, Location ] ] = sorted( (t, loc) for t, loc, is_at in known_changes( "at" ) if is_at )
    assert arrivals and arrivals[ 0 ][ 0 ] <= current_time, "chronicle does not say where the agent is"
    stable_at: Dict[ Patient, int ] = {
        patient: t for t, patient, is_stable in known_changes( "is_stable" ) if is_stable
    }
    # a move or stabilize that has already started has to finish first
    busy_until: int = max( [ current_time, *[ t for t, _ in arrivals ], *stable_at.values() ] )
    agent_action_lst: List = [ x for x in sol_plan if x[ 0 ] not in { "press_button", "finish_organize" } ]
    for name, (start, end), *args in sorted( agent_action_lst, key=lambda x: x[ 1 ] ):
        assert end == start + 1 and start >= busy_until, f"{name} at {start} is in the past or overlaps another action"
        busy_until = end
        if name == "move":
            assert arrivals[ -1 ][ 1 ] == args[ 0 ], f"agent is not at {args[ 0 ]} at {start}"
            connection = tuple( args )
            assert connection in rigid_relations.connections
            # as in the move action, the gate has to be open when the move starts
            if rigid_relations.is_gated[ connection ]:
                assert gate_is_open( connection, start ), f"gate {connection} is closed at {start}"
            arrivals.append( (end, args[ 1 ]) )
        else:
            assert name == "stabilize"
            assert arrivals[ -1 ][ 1 ] == rigid_relations.patient_at[ args[ 0 ] ], f"agent is not with {args[ 0 ]}"
            stable_at[ args[ 0 ] ] = end

    # buttons are pressed by an agent standing at them, and only while their gates are closed
    for name, (start, *rest), *args in sol_plan:
        if name == "press_button":
            button = args[ 0 ]
            assert start >= current_time, f"{button} is pressed in the past at {start}"
            open_time = rigid_relations.open_time[ button ]
            assert rest == [ start + 1, start + 1 + open_time, start + 2 + open_time ]
            loc = [ loc for t, loc in arrivals if t <= start ][ -1 ]
            assert loc == rigid_relations.button_at[ button ], f"agent is not at {button} at {start}"
            for gate in rigid_relations.opens[ button ]:
                assert not gate_is_open( gate, start ), f"gate {gate} is already open"

    # the closing action takes one time unit and starts once every patient is stable
    for name, times, *args in sol_plan:
        if name == "finish_organize":
            assert times[ 0 ] >= current_time and times[ 1 ] == times[ 0 ] + 1
            for patient in value_chronicle.domain_objects[ "patients" ]:
                assert stable_at[ patient ] <= times[ 0 ], f"{patient} is not stable at {times[ 0 ]}"

    # every patient is stable in time
    for patient, limit in rigid_relations.patient_stabilization_limit.items():
        assert patient in stable_at, f"{patient} is never stabilized"
        assert stable_at[ patient ] - first_time <= limit, f"{patient} is stabilized after {limit}"


# checks that every assertion in the final chronicle is connected to the node that added it
# parameters:
#   planner: planner that has just finished planning, its state is the final reference chronicle
#   reference_chronicle: reference chronicle that was given to the planner
#   value_chronicle: value chronicle that was given to the planner
# returns: nothing, raises AssertionError on the first problem found
# assumptions: planning succeeded
# limitations: which node added an assertion is only checked for action effects and for gates being held open
def assert_node_ids_valid(
        planner: IPyHOP, reference_chronicle: ButtonMazeReferenceChronicle, value_chronicle: ButtonMazeValueChronicle,
):
    nodes = planner.sol_tree.nodes

    # assertions in effect with the node that added them, as (node id, assertion)
    def with_node_ids(node_ids: Dict, assertions: Dict, lengths: Dict, original_lengths: Dict) -> set:
        result = set()
        for k, n in lengths.items():
            assert len( node_ids[ k ] ) >= n
            # facts given to the planner belong to the root, everything else to a node still in the tree
            assert all( x == 0 for x in node_ids[ k ][ :original_lengths[ k ] ] )
            assert all( x != 0 and x in nodes for x in node_ids[ k ][ original_lengths[ k ]:n ] )
            result.update( zip( node_ids[ k ][ :n ], assertions[ k ][ :n ] ) )
        return result

    changes = with_node_ids(
            planner.change_node_ids, value_chronicle.changes, planner.state.changes, reference_chronicle.changes,
    )
    persistences = with_node_ids(
            planner.persistence_node_ids, value_chronicle.persistences, planner.state.persistences,
            reference_chronicle.persistences,
    )
    # effects belong to the TSA node that lists them
    assert { x for x in changes if nodes[ x[ 0 ] ][ "type" ] == "TSA" } == {
        (node_id, change) for node_id in nodes if nodes[ node_id ][ "type" ] == "TSA"
        for change in nodes[ node_id ][ "info" ][ 2 ]
    }
    # a gate is held open by the button press that opened it
    for node_id in nodes:
        info = nodes[ node_id ][ "info" ]
        if nodes[ node_id ][ "type" ] == "A" and info[ 0 ] == "press_button":
            _, t_open, t_close_start, _ = info[ 1 ]
            for gate in value_chronicle.rigid_relations.opens[ info[ 2 ] ]:
                assert (node_id, (t_open, t_close_start, "is_open", gate, True)) in persistences


# checks that the constraints kept by the temporal network lead to its bounds and are connected to nodes
# parameters:
#   planner: planner that has just finished planning, its state is the final reference chronicle
#   value_chronicle: value chronicle that was given to the planner
# returns: nothing, raises AssertionError on the first problem found
# assumptions: planning succeeded
# limitations: which node added a constraint is only checked for how long a button press takes to open a gate
def assert_constraints_valid(planner: IPyHOP, value_chronicle: ButtonMazeValueChronicle):
    stn: TemporalNetwork = value_chronicle.temporal_network
    nodes = planner.sol_tree.nodes
    # one node id for each constraint, and nothing left over from backtracking
    assert len( stn.constraint_lst ) == planner.state.temporal_constraints == len( planner.constraint_node_ids )
    assert all( x in nodes for x in planner.constraint_node_ids )

    # a network made from only the constraints has the same bounds
    def bounds_of(network: TemporalNetwork) -> Dict:
        return { tuple( sorted( x ) ): network.find_edge( *sorted( x ) )[ 2 ] for x in network.min_stn.edges }

    remade_stn: TemporalNetwork = TemporalNetwork( stn.t_min, stn.t_max )
    remade_stn.add_temporal_constraints_from( stn.constraint_lst )
    assert bounds_of( remade_stn ) == bounds_of( stn )

    constraints = set( zip( planner.constraint_node_ids, stn.constraint_lst ) )
    for node_id in nodes:
        info = nodes[ node_id ][ "info" ]
        if nodes[ node_id ][ "type" ] == "A" and info[ 0 ] == "press_button":
            t_start, t_open, _, _ = info[ 1 ]
            assert (node_id, (t_open, "==", t_start, 1)) in constraints


# checks a plan both against the planner's chronicle and against the rules of the maze
# any valid plan is accepted, it does not have to be the shortest
# parameters:
#   planner: planner that has just finished planning
#   sol_plan: scheduled plan the planner returned
#   reference_chronicle: reference chronicle that was given to the planner
#   value_chronicle: value chronicle that was given to the planner
#   goal_lst: goals that were given to the planner
#   current_time_point: label of the time point planning started from
# returns: nothing, raises AssertionError on the first problem found
# assumptions: those of assert_chronicle_valid and assert_plan_executable
# limitations: an empty plan is rejected, even if the goals already hold at the start
def assert_valid_plan(
        planner: IPyHOP, sol_plan: List, reference_chronicle: ButtonMazeReferenceChronicle,
        value_chronicle: ButtonMazeValueChronicle, goal_lst: List, current_time_point: int,
):
    assert sol_plan
    # the times the planner keeps for its labels are the ones used in the returned plan
    labeled_plan = planner.sol_plan
    time_of: Dict[ int, int ] = planner.schedule_dict
    assert { (x[ 0 ], tuple( time_of[ t ] for t in x[ 1 ] ), *x[ 2: ]) for x in labeled_plan } == set( sol_plan )
    assert_node_ids_valid( planner, reference_chronicle, value_chronicle )
    assert_constraints_valid( planner, value_chronicle )
    assert_chronicle_valid( planner, value_chronicle, goal_lst )
    assert_plan_executable( sol_plan, reference_chronicle, value_chronicle, current_time_point )


# plans a trip from location 0 to goal_loc in a maze with the button Red at location 0 and possibly a second one, Blue
# parameters:
#   connections: one-way connections of the maze
#   gates: connections that are gated and opened by Red
#   goal_loc: location to reach
#   open_time: how long the gates stay open, in time units
#   deadline: latest time to reach goal_loc
#   has_plan: whether there should be a plan
#   blue_gates: connections that are gated and opened by Blue, empty if there is no such button
#   blue_loc: location of the button Blue
#   first_goal_loc: location that has to be reached before goal_loc, as an input goal of its own, None if there is none
# returns: tuple of the planner after planning and its value chronicle, raises AssertionError if the plan is not
# valid or
#   if there is a plan although there should be none
# assumptions: none
# limitations: no patients
def plan_trip(
        connections: List, gates: List, goal_loc: int, open_time: int = 10, deadline: int = 5, has_plan: bool = True,
        blue_gates: Tuple = (), blue_loc: int = 0, first_goal_loc: Optional[ int ] = None,
) -> Tuple[ IPyHOP, ButtonMazeValueChronicle ]:
    locations = sorted( { x for connection in connections for x in connection } )
    opened_by = { **{ x: "Red" for x in gates }, **{ x: "Blue" for x in blue_gates } }
    button_at = { "Red": 0, "Blue": blue_loc } if blue_gates else { "Red": 0 }
    rigid_relations = ButtonMazeRigidRelations(
            button_at, OrderedSet( connections ), { x: x in opened_by for x in connections }, { },
            opened_by, { x: open_time for x in button_at }, { },
    )
    stn: TemporalNetwork = TemporalNetwork( 0, 40 )
    t_s, t_e = stn.get_n_new_time_point_labels( 2 )
    stn.add_temporal_constraints_from( [ (t_e, ">", t_s, 0), (t_e, "<=", t_s, deadline) ] )
    goal_lst: List[ TemporalGoal ] = [ (t_e, "at", goal_loc, True) ]
    if first_goal_loc is not None:
        t_first: int = stn.get_n_new_time_point_labels( 1 )[ 0 ]
        stn.add_temporal_constraints_from( [ (t_first, ">", t_s, 0), (t_first, "<", t_e, 0) ] )
        goal_lst.insert( 0, (t_first, "at", first_goal_loc, True) )
    reference_chronicle, value_chronicle = make_button_maze_chronicle_pair(
            [ t_s ], [ x[ 0 ] for x in goal_lst ],
            {
                "at": [ (t_s, "at", x, x == 0) for x in locations ],
                "is_open": [ (t_s, "is_open", x, False) for x in opened_by ],
                "is_stable": [ ],
            },
            { "at": [ ], "is_open": [ ], "is_stable": [ ] },
            stn, { "locations": locations, "connections": connections, "patients": [ ], "buttons": [ *button_at ] },
            rigid_relations,
    )
    planner = IPyHOP( temporal_methods_instance, temporal_actions_instance )
    sol_plan = planner.plan( reference_chronicle, goal_lst, value_chronicle=value_chronicle )
    if has_plan:
        assert_valid_plan( planner, sol_plan, reference_chronicle, value_chronicle, goal_lst, t_s )
    else:
        assert sol_plan is None
    return planner, value_chronicle


# the agent starts at the button, so the goal to be there already holds and must not be tried again forever
# parameters: none
# returns: None
# assumptions: none
# limitations: if the search does not end, neither does the test
def test_goal_that_holds_is_not_retried_forever():
    connections = [ (0, 1), (1, 0), (1, 2), (2, 1), (2, 3), (3, 2), (3, 4), (4, 3) ]
    # there is time to spare, so the first choices can fail and have to be taken back
    plan_trip( connections, [ (0, 1) ], 4, open_time=2, deadline=12 )
    # the gate is only open at 1 and takes 2 time units to get to
    plan_trip( connections, [ (2, 3) ], 3, open_time=0, deadline=3, has_plan=False )


# the button for the last gate is behind the gate of the other button, so both have to be pressed
# parameters: none
# returns: None
# assumptions: none
# limitations: none
def test_button_behind_other_gate():
    red_gates, blue_gates = [ (0, 2), (2, 0) ], ((0, 1), (1, 0))
    planner, _ = plan_trip(
            [ *red_gates, *blue_gates ], red_gates, 1, open_time=2, deadline=7, blue_gates=blue_gates, blue_loc=2,
    )
    assert { x[ 2 ] for x in planner.sol_plan if x[ 0 ] == "press_button" } == { "Red", "Blue" }


# the gate closes before the goal can be reached, which is fine because the agent is already through it
# parameters: none
# returns: None
# assumptions: none
# limitations: none
def test_gate_closes_before_goal():
    gate = (0, 1)
    connections = [ gate, (1, 0), (1, 2), (2, 1), (2, 3), (3, 2), (3, 4), (4, 3) ]
    planner, value_chronicle = plan_trip( connections, [ gate ], 4, open_time=2 )
    time_of = planner.schedule_dict
    closing_time = max( time_of[ x[ 0 ] ] for x in value_chronicle.changes[ "is_open" ] if not x[ -1 ] )
    arrival_time = max( time_of[ x[ 0 ] ] for x in value_chronicle.changes[ "at" ] if x[ 2 ] == 4 and x[ -1 ] )
    assert closing_time == 4 and arrival_time == 5


# checks that the planner's data still fits together after _prepare_repair
# parameters:
#   planner: planner after _prepare_repair
#   value_chronicle: its value chronicle
#   current_time: time that was given to _prepare_repair
# returns: nothing, raises AssertionError on the first problem found
# assumptions: none
# limitations: does not check that observations were applied correctly
def assert_repair_consistent(planner: IPyHOP, value_chronicle: ButtonMazeValueChronicle, current_time: int):
    stn: TemporalNetwork = value_chronicle.temporal_network
    state = planner.state
    # the kept constraints lead to the same times as before
    remade_stn: TemporalNetwork = TemporalNetwork( stn.t_min, stn.t_max )
    remade_stn.add_temporal_constraints_from( stn.constraint_lst )
    assert planner.schedule_dict == stn.assign_values_to_time_points() == remade_stn.assign_values_to_time_points()
    assert state.temporal_constraints == len( stn.constraint_lst ) == len( planner.constraint_node_ids )
    # time points through now are in order, later ones still have to be placed
    time_of = planner.schedule_dict
    times = [ time_of[ x ] for x in state.t_ordered ]
    assert times == sorted( times ) and times[ -1 ] == current_time
    assert all( time_of[ x ] > current_time for x in state.t_unordered )
    assert sorted( state.t_ordered + state.t_unordered ) == sorted( time_of )
    # each has one TOC node, which is open if it still has to be placed
    nodes = planner.sol_tree.nodes
    toc_nodes = [ nodes[ x ] for x in nodes if nodes[ x ][ "type" ] == "TOC" ]
    for status, time_points in (("C", state.t_ordered), ("O", state.t_unordered)):
        assert sorted( x[ "info" ][ 1 ] for x in toc_nodes if x[ "status" ] == status ) == sorted( time_points )
    # one node id for each assertion
    for k, n in state.changes.items():
        assert n == len( value_chronicle.changes[ k ] ) == len( planner.change_node_ids[ k ] )
    for k, n in state.persistences.items():
        assert n == len( value_chronicle.persistences[ k ] ) == len( planner.persistence_node_ids[ k ] )


# one button opens two gates and only one of them is seen closed too early, the other must not be affected
# parameters: none
# returns: None
# assumptions: none
# limitations: none
def test_plan_repair_two_gates():
    gate_a, gate_b = (0, 1), (0, 2)
    planner, value_chronicle = plan_trip( [ gate_a, (1, 0), gate_b, (2, 0) ], [ gate_a, gate_b ], 1 )
    nodes = planner.sol_tree.nodes
    press_id = next( x for x in nodes if nodes[ x ][ "info" ][ 0 ] == "press_button" )
    press_ids = { press_id, *planner.sol_tree.successors( press_id ) }

    # assertions about gate b that were added by the given nodes
    def about_gate_b(node_ids: Dict, assertions: Dict, owners: set) -> set:
        return { x for i, x in zip( node_ids[ "is_open" ], assertions[ "is_open" ] ) if i in owners and gate_b in x }

    old_changes = about_gate_b( planner.change_node_ids, value_chronicle.changes, press_ids )
    old_persistences = about_gate_b( planner.persistence_node_ids, value_chronicle.persistences, press_ids )
    assert len( old_changes ) == 2 and len( old_persistences ) == 2

    # the press and the goal whose method made it both say that gate a stays open
    assert planner._prepare_repair( 4, [ ("is_open", gate_a, False) ] ) == {
        press_id, next( planner.sol_tree.predecessors( press_id ) )
    }
    assert_repair_consistent( planner, value_chronicle, 4 )
    time_of = planner.schedule_dict
    assert old_changes <= about_gate_b( planner.change_node_ids, value_chronicle.changes, press_ids )
    assert old_persistences <= about_gate_b( planner.persistence_node_ids, value_chronicle.persistences, press_ids )
    # gate a opened at 1, was seen closed at 4 and does not close again
    assert { (time_of[ x[ 0 ] ], x[ -1 ]) for x in value_chronicle.changes[ "is_open" ] if gate_a in x } == {
        (0, False), (1, True), (4, False)
    }
    assert max( time_of[ x[ 1 ] ] for x in value_chronicle.persistences[ "is_open" ] if gate_a in x and x[ -1 ] ) == 3


# after a gate is seen closed too early, its button can be pressed again
# parameters: none
# returns: None
# assumptions: none
# limitations: calls press_button directly, since _prepare_repair does not repair broken nodes
def test_plan_repair_press_again():
    gate = (0, 1)
    planner, value_chronicle = plan_trip( [ gate, (1, 0) ], [ gate ], 1 )
    planner._prepare_repair( 4, [ ("is_open", gate, False), ("at", 0, True), ("at", 1, False) ] )
    assert_repair_consistent( planner, value_chronicle, 4 )
    # one time unit after the observation
    stn: TemporalNetwork = value_chronicle.temporal_network
    time_points = stn.get_n_new_time_point_labels( 4 )
    assert stn.add_temporal_constraints_from( [ (time_points[ 0 ], "==", 0, 5) ] )[ 0 ]
    press_button = temporal_actions_instance.action_dict[ "press_button" ]
    assert press_button( planner.state, value_chronicle, tuple( time_points ), "Red" ) is not None


# a gate that should open right now stays closed, and only what has started by now is protected
# parameters: none
# returns: None
# assumptions: the plan presses the button at 0, starts the first move at 1 and then moves without waiting
# limitations: none
def test_plan_repair_effect_due_now():
    gate = (2, 3)
    connections = [ (0, 1), (1, 0), (1, 2), (2, 1), gate, (3, 2) ]
    planner, value_chronicle = plan_trip( connections, [ gate ], 3 )
    nodes = planner.sol_tree.nodes
    contradicted_ids = planner._prepare_repair( 1, [ ("is_open", gate, False) ] )
    assert_repair_consistent( planner, value_chronicle, 1 )
    # the press did not open the gate, so the move through it and the goal behind it are broken as well
    goal_id = next( x for x in planner.sol_tree.successors( 0 ) if nodes[ x ][ "type" ] == "G" )
    assert goal_id in contradicted_ids
    assert { nodes[ x ][ "info" ][ 2: ] for x in contradicted_ids if nodes[ x ][ "type" ] == "A" } == { ("Red",), gate }
    time_of = planner.schedule_dict
    # neither the opening nor the closing is left
    assert { (time_of[ x[ 0 ] ], x[ -1 ]) for x in value_chronicle.changes[ "is_open" ] } == { (0, False), (1, False) }
    # the move that starts now will arrive, the next one can still be replaced and the one through the gate is gone
    arrivals = {
        (time_of[ x[ 0 ] ], x[ 2 ]): is_protected( planner, i )
        for i, x in zip( planner.change_node_ids[ "at" ], value_chronicle.changes[ "at" ] ) if x[ -1 ]
    }
    assert arrivals == { (0, 0): True, (2, 1): True, (3, 2): False }


# plans a trip, repairs it and collects what is left of its moves
# parameters:
#   connections: one-way connections of the maze
#   gate: the only gated connection
#   goal_loc: location to reach within 5 time units
#   current_time: time to repair at
#   observation_lst: observations to repair with
# returns: tuple of the ids of broken nodes, the broken moves as (start_loc, end_loc), whether the original goal is
#   broken, and the times and locations at which the chronicle still says the agent is somewhere
# assumptions: those of plan_trip
# limitations: none
def repair_trip(
        connections: List, gate: Tuple, goal_loc: int, current_time: int, observation_lst: List,
) -> Tuple[ set, set, bool, set ]:
    planner, value_chronicle = plan_trip( connections, [ gate ], goal_loc )
    nodes = planner.sol_tree.nodes
    goal_id = next( x for x in planner.sol_tree.successors( 0 ) if nodes[ x ][ "type" ] == "G" )
    broken_ids = planner._prepare_repair( current_time, observation_lst )
    assert_repair_consistent( planner, value_chronicle, current_time )
    broken_moves = { nodes[ x ][ "info" ][ 2: ] for x in broken_ids if nodes[ x ][ "info" ][ 0 ] == "move" }
    time_of = planner.schedule_dict
    agent_at = { (time_of[ x[ 0 ] ], x[ 2 ]) for x in value_chronicle.changes[ "at" ] if x[ -1 ] }
    return broken_ids, broken_moves, goal_id in broken_ids, agent_at


# a move fails, so the next one cannot start now and everything after it is broken as well
# parameters: none
# returns: None
# assumptions: the plan presses the button at 0, starts the first move at 1 and then moves without waiting
# limitations: none
def test_plan_repair_failed_move():
    connections = [ (0, 1), (1, 0), (1, 2), (2, 1), (2, 3), (3, 2) ]
    _, broken_moves, goal_broken, agent_at = repair_trip(
            connections, (2, 3), 3, 2, [ ("at", 0, True), ("at", 1, False) ],
    )
    assert broken_moves == { (0, 1), (1, 2), (2, 3) } and goal_broken
    # the agent is where it was observed and does not appear anywhere else
    assert agent_at == { (0, 0), (2, 0) }


# a move should start right now through a gate that is seen closed, so it has not started
# parameters: none
# returns: None
# assumptions: the plan presses the button at 0 and starts the first move at 1
# limitations: none
def test_plan_repair_gate_closed_at_start():
    gate = (0, 1)
    _, broken_moves, goal_broken, agent_at = repair_trip(
            [ gate, (1, 0), (1, 2), (2, 1) ], gate, 2, 1, [ ("is_open", gate, False) ],
    )
    assert broken_moves == { (0, 1), (1, 2) } and goal_broken
    assert agent_at == { (0, 0) }


# without anything unexpected no node is broken, whenever repair starts
# parameters: none
# returns: None
# assumptions: the plan takes 4 time units and the gate closes at 12
# limitations: none
def test_plan_repair_nothing_unexpected():
    connections = [ (0, 1), (1, 0), (1, 2), (2, 1), (2, 3), (3, 2) ]
    for current_time in [ 1, 2, 3, 4, 5, 12, 13 ]:
        broken_ids, _, _, agent_at = repair_trip( connections, (2, 3), 3, current_time, [ ] )
        assert broken_ids == set()
        assert agent_at == { (0, 0), (2, 1), (3, 2), (4, 3) }


# the goal should be reached right now but is seen not to be, so it is contradicted
# parameters: none
# returns: None
# assumptions: the plan presses the button at 0 and moves at 1, so the goal is reached at 2
# limitations: none
def test_plan_repair_goal_due_now():
    gate = (0, 1)
    planner, value_chronicle = plan_trip( [ gate, (1, 0) ], [ gate ], 1 )
    nodes = planner.sol_tree.nodes
    goal_id = next( x for x in planner.sol_tree.successors( 0 ) if nodes[ x ][ "type" ] == "G" )
    time_of = planner.schedule_dict
    assert time_of[ nodes[ goal_id ][ "info" ][ 0 ] ] == 2
    contradicted_ids = planner._prepare_repair( 2, [ ("at", 0, True), ("at", 1, False) ] )
    assert_repair_consistent( planner, value_chronicle, 2 )
    assert goal_id in contradicted_ids
    # the move has started and did not arrive
    assert { nodes[ x ][ "info" ][ 2: ] for x in contradicted_ids if nodes[ x ][ "type" ] == "A" } == { gate }
    # nothing says anymore that the agent arrived
    assert { (time_of[ x[ 0 ] ], x[ -1 ]) for x in value_chronicle.changes[ "at" ] if x[ 2 ] == 1 } == {
        (0, False), (2, False)
    }


# checks a repaired plan both against the planner's chronicle and against the rules of the maze
# any valid repair is accepted, it does not have to be the shortest
# parameters:
#   planner: planner after plan_repair
#   repaired_plan: what plan_repair returned, the actions that had not started yet
#   value_chronicle: its value chronicle
#   goal_lst: input goals
#   current_time: time that was given to plan_repair
# returns: nothing, raises AssertionError on the first problem found
# assumptions: those of assert_chronicle_valid and assert_plan_executable
# limitations: does not check which choices of the old plan were kept
def assert_valid_repair(
        planner: IPyHOP, repaired_plan: List, value_chronicle: ButtonMazeValueChronicle, goal_lst: List,
        current_time: int,
):
    assert repaired_plan is not None
    # nothing contradicts itself and the input goals hold, this also covers what happened before the repair
    assert_chronicle_valid( planner, value_chronicle, goal_lst )

    # for the replay, only keep what was known before the search: the past, the observations and pending effects
    # the last two belong to the root or a started action, what the kept and new choices add later to other nodes
    state = planner.state
    known_changes: Dict[ str, List ] = {
        predicate: [
            # the lists can still contain entries from backtracking, only the first ones are in effect
            x for node_id, x in zip( planner.change_node_ids[ predicate ], change_lst[ :state.changes[ predicate ] ] )
            if is_protected( planner, node_id ) or planner.schedule_dict[ x[ 0 ] ] <= current_time
        ]
        for predicate, change_lst in value_chronicle.changes.items()
    }
    known_reference, known_value = make_button_maze_chronicle_pair(
            state.t_ordered, state.t_unordered, known_changes, { x: [ ] for x in known_changes },
            value_chronicle.temporal_network, value_chronicle.domain_objects, value_chronicle.rigid_relations,
    )
    # the replay needs a label for the current time, any label with that value will do
    current_time_point: int = next( x for x, t in planner.schedule_dict.items() if t == current_time )
    assert_plan_executable( repaired_plan, known_reference, known_value, current_time_point )


# a move fails and the agent stays where it is, so the rest of the way has to be planned again
# parameters: none
# returns: None
# assumptions: the old plan presses the button at 0 and moves from 0 to 1, 2 and 3 without waiting for longer than needed
# limitations: one input goal, so all moves that are still to be done are broken
def test_plan_repair_after_failed_move():
    connections = [ (0, 1), (1, 0), (1, 2), (2, 1), (2, 3), (3, 2) ]
    for gate, open_time, current_time, old_loc, expected_loc, press_again in (
            # the first move should arrive at 1 at t=2, or the second one at 2 at t=3
            ((0, 1), 10, 2, 0, 1, False),
            ((0, 1), 10, 3, 1, 2, False),
            ((1, 2), 10, 2, 0, 1, False),
            ((1, 2), 10, 3, 1, 2, False),
            ((2, 3), 10, 2, 0, 1, False),
            ((2, 3), 10, 3, 1, 2, False),
            # the gate is only open at 1, so the button has to be pressed again
            ((0, 1), 0, 2, 0, 1, True),
    ):
        planner, value_chronicle = plan_trip( connections, [ gate ], 3, open_time=open_time, deadline=12 )
        nodes = planner.sol_tree.nodes
        goal_lst = [ nodes[ x ][ "info" ] for x in planner.sol_tree.successors( 0 ) if nodes[ x ][ "type" ] == "G" ]

        # the agent is still where the failed move started
        observation_lst = [ ("at", old_loc, True), ("at", expected_loc, False) ]
        repaired_plan = planner.plan_repair( current_time, observation_lst )
        assert_valid_repair( planner, repaired_plan, value_chronicle, goal_lst, current_time )

        # the failed move has to be done again
        assert (old_loc, expected_loc) in { x[ 2: ] for x in repaired_plan if x[ 0 ] == "move" }
        assert any( x[ 0 ] == "press_button" for x in repaired_plan ) == press_again


# without anything unexpected, repair returns what is left of the old plan at the same times
# parameters: none
# returns: None
# assumptions: the old plan presses the button at 0 and moves at 1, 2 and 3, and the gate stays open until after 6
# limitations: one input goal
def test_plan_repair_keeps_working_plan():
    gate = (2, 3)
    connections = [ (0, 1), (1, 0), (1, 2), (2, 1), gate, (3, 2) ]
    for current_time in range( 1, 7 ):
        # the agent reaches 1 at t=2, 2 at t=3 and 3 at t=4, where it stays
        current_loc = min( current_time - 1, 3 )
        # everything that can be observed, all as the plan expects it
        expected_lst = [ ("at", x, x == current_loc) for x in range( 4 ) ] + [ ("is_open", gate, True) ]
        for observation_lst in ([ ], expected_lst):
            planner, value_chronicle = plan_trip( connections, [ gate ], 3, deadline=12 )
            nodes = planner.sol_tree.nodes
            goal_lst = [
                nodes[ x ][ "info" ] for x in planner.sol_tree.successors( 0 ) if nodes[ x ][ "type" ] == "G"
            ]
            # sol_plan has labels, so exchange them for their time values before the repair works out new ones
            old_plan = [
                (x[ 0 ], tuple( planner.schedule_dict[ t ] for t in x[ 1 ] ), *x[ 2: ]) for x in planner.sol_plan
            ]

            repaired_plan = planner.plan_repair( current_time, observation_lst )
            assert_valid_repair( planner, repaired_plan, value_chronicle, goal_lst, current_time )
            # an action that starts exactly now has started, so it is not listed anymore
            assert set( repaired_plan ) == { x for x in old_plan if x[ 1 ][ 0 ] > current_time }
            # the last move starts at 3, after that nothing is left to do, which is not the same as no repair (None)
            assert (repaired_plan == [ ]) == (current_time >= 3)


# a goal was reached, and later the gate on the way there is seen closed too early, so what its method added is broken
# the goal still held at its own time, so nothing has to be done for it again
# parameters: none
# returns: None
# assumptions: the old plan presses the button at 0, passes the gate at 1 and then moves without waiting
# limitations: only the gate is observed, the agent is where the plan expects it
def test_plan_repair_goal_already_reached():
    gate = (0, 1)
    connections = [ gate, (1, 2), (2, 1), (2, 3), (3, 2), (3, 4), (4, 3) ]
    for first_goal_loc, goal_loc, current_time, goal_time, nothing_left in (
            # the only goal is reached at 2
            (None, 1, 4, 2, True),
            # the first goal is reached at 2, the second one at 5 is still ahead or was reached as well
            (1, 4, 3, 2, False),
            (1, 4, 6, 2, True),
    ):
        planner, value_chronicle = plan_trip(
                connections, [ gate ], goal_loc, deadline=14, first_goal_loc=first_goal_loc,
        )
        nodes = planner.sol_tree.nodes
        goal_ids = [ x for x in planner.sol_tree.successors( 0 ) if nodes[ x ][ "type" ] == "G" ]
        goal_lst = [ nodes[ x ][ "info" ] for x in goal_ids ]
        # the first goal in the list is the one that was reached before the current time
        assert planner.schedule_dict[ goal_lst[ 0 ][ 0 ] ] == goal_time < current_time

        repaired_plan = planner.plan_repair( current_time, [ ("is_open", gate, False) ] )
        assert_valid_repair( planner, repaired_plan, value_chronicle, goal_lst, current_time )
        # an empty plan means that nothing is left to do, None would mean that there is no repair
        assert (repaired_plan == [ ]) == nothing_left
        # the goal was planned again without any subgoals, and it was still reached at the same time
        assert [ nodes[ x ][ "type" ] for x in planner.sol_tree.successors( goal_ids[ 0 ] ) ] == [ "VG" ]
        assert planner.schedule_dict[ goal_lst[ 0 ][ 0 ] ] == goal_time


# the first repair finds nothing broken, and after execution resumes a move fails, so there is a second repair
# parameters: none
# returns: None
# assumptions: the old plan presses the button at 0 and moves from 0 to 1, 2 and 3 at 1, 2 and 3
# limitations: one input goal, and the second repair does not contradict a pending effect
def test_plan_repair_twice_nothing_broken_first():
    gate = (2, 3)
    connections = [ (0, 1), (1, 0), (1, 2), (2, 1), gate, (3, 2) ]
    for first_time, second_time, old_loc, expected_loc in (
            # the first move should arrive at 1 at t=2, or the second one at 2 at t=3
            (1, 2, 0, 1),
            (1, 3, 1, 2),
            (2, 3, 1, 2),
    ):
        planner, value_chronicle = plan_trip( connections, [ gate ], 3, deadline=12 )
        nodes = planner.sol_tree.nodes
        goal_lst = [ nodes[ x ][ "info" ] for x in planner.sol_tree.successors( 0 ) if nodes[ x ][ "type" ] == "G" ]

        unchanged_plan = planner.plan_repair( first_time, [ ] )
        assert_valid_repair( planner, unchanged_plan, value_chronicle, goal_lst, first_time )

        # the agent is still where the failed move started
        observation_lst = [ ("at", old_loc, True), ("at", expected_loc, False) ]
        repaired_plan = planner.plan_repair( second_time, observation_lst )
        assert_valid_repair( planner, repaired_plan, value_chronicle, goal_lst, second_time )
        # the failed move has to be done again
        assert (old_loc, expected_loc) in { x[ 2: ] for x in repaired_plan if x[ 0 ] == "move" }


# the agent can only stabilize one patient at a time, so the domain refuses two patients at the same location
# parameters: none
# returns: None
# assumptions: none
# limitations: none
def test_one_patient_at_each_location():
    connections = [ (0, 1), (1, 0) ]
    is_gated = { x: False for x in connections }
    limits = { "Pink": 6, "Blue": 6 }
    ButtonMazeRigidRelations( { }, OrderedSet( connections ), is_gated, limits, { }, { }, { "Pink": 0, "Blue": 1 } )
    with pytest.raises( ValueError, match="at most one patient" ):
        ButtonMazeRigidRelations( { }, OrderedSet( connections ), is_gated, limits, { }, { }, { "Pink": 1, "Blue": 1 } )


# makes a maze with the locations 0 - 1 - 2 in a line, Pink at 1, Blue at 2 and the agent at 0, and plans for it
# parameters:
#   is_explicit: whether the input says that the patients are not stable, instead of leaving it to the default
# returns: tuple of the planner, value chronicle, input reference chronicle, goals, start label and plan
# assumptions: none
# limitations: no gates, the limits are so tight that Pink has to be first and Blue has one time unit to spare
def plan_two_patients(is_explicit: bool) -> Tuple:
    connections = [ (0, 1), (1, 0), (1, 2), (2, 1) ]
    patient_at = { "Pink": 1, "Blue": 2 }
    rigid_relations = ButtonMazeRigidRelations(
            { }, OrderedSet( connections ), { x: False for x in connections }, { "Pink": 2, "Blue": 5 }, { }, { },
            patient_at,
    )
    stn: TemporalNetwork = TemporalNetwork( 0, 20 )
    t_s, t_e = stn.get_n_new_time_point_labels( 2 )
    stn.add_temporal_constraints_from( [ (t_e, ">", t_s, 0) ] )
    goal_lst: List[ TemporalGoal ] = [ (t_e, "is_organized", True) ]
    reference_chronicle, value_chronicle = make_button_maze_chronicle_pair(
            [ t_s ], [ t_e ],
            {
                "at": [ (t_s, "at", 0, True) ], "is_open": [ ], "is_organized": [ ],
                "is_stable": [ (t_s, "is_stable", x, False) for x in patient_at if is_explicit ],
            },
            { "at": [ ], "is_open": [ ], "is_stable": [ ], "is_organized": [ ] },
            stn, { "locations": [ 0, 1, 2 ], "connections": connections, "patients": [ *patient_at ], "buttons": [ ] },
            rigid_relations,
    )
    planner = IPyHOP( temporal_methods_instance, temporal_actions_instance )
    sol_plan = planner.plan( reference_chronicle, goal_lst, value_chronicle=value_chronicle )
    return planner, value_chronicle, reference_chronicle, goal_lst, t_s, sol_plan


# the input may say explicitly that patients are not stable, this must not rule out that they become stable later
# parameters: none
# returns: None
# assumptions: none
# limitations: none
def test_patients_explicitly_not_stable():
    planner, value_chronicle, reference_chronicle, goal_lst, t_s, sol_plan = plan_two_patients( True )
    assert_valid_plan( planner, sol_plan, reference_chronicle, value_chronicle, goal_lst, t_s )


# stabilizing the last patient fails, only that patient has to be stabilized again
# there is just enough time if this starts right away, a needless goal for the other patient would delay it
# parameters: none
# returns: None
# assumptions: none
# limitations: the first patient stays stable
def test_plan_repair_stabilize_failed():
    planner, value_chronicle, _, goal_lst, _, sol_plan = plan_two_patients( False )
    assert ("stabilize", (3, 4), "Blue") in sol_plan
    repaired_plan = planner.plan_repair( 4, [ ("is_stable", "Blue", False) ] )
    assert_valid_repair( planner, repaired_plan, value_chronicle, goal_lst, 4 )
    assert [ x[ 2 ] for x in repaired_plan if x[ 0 ] == "stabilize" ] == [ "Blue" ]


# the move to a patient fails just when stabilizing should start, so stabilizing cannot start either
# that it needed the patient not to be stable must not be kept as if it had happened, it would rule out every new plan
# parameters: none
# returns: None
# assumptions: the old plan moves to the patient at 1 without waiting, so stabilizing should start at 1
# limitations: one patient and no gates
def test_plan_repair_stabilize_cannot_start():
    connections = [ (0, 1), (1, 0) ]
    rigid_relations = ButtonMazeRigidRelations(
            { }, OrderedSet( connections ), { x: False for x in connections }, { "Pink": 6 }, { }, { }, { "Pink": 1 },
    )
    stn: TemporalNetwork = TemporalNetwork( 0, 20 )
    t_s, t_e = stn.get_n_new_time_point_labels( 2 )
    stn.add_temporal_constraints_from( [ (t_e, ">", t_s, 0) ] )
    goal_lst: List[ TemporalGoal ] = [ (t_e, "is_organized", True) ]
    reference_chronicle, value_chronicle = make_button_maze_chronicle_pair(
            [ t_s ], [ t_e ],
            { "at": [ (t_s, "at", 0, True) ], "is_open": [ ], "is_stable": [ ], "is_organized": [ ] },
            { "at": [ ], "is_open": [ ], "is_stable": [ ], "is_organized": [ ] },
            stn, { "locations": [ 0, 1 ], "connections": connections, "patients": [ "Pink" ], "buttons": [ ] },
            rigid_relations,
    )
    planner = IPyHOP( temporal_methods_instance, temporal_actions_instance )
    sol_plan = planner.plan( reference_chronicle, goal_lst, value_chronicle=value_chronicle )
    assert ("stabilize", (1, 2), "Pink") in sol_plan

    repaired_plan = planner.plan_repair( 1, [ ("at", 0, True), ("at", 1, False) ] )
    assert_valid_repair( planner, repaired_plan, value_chronicle, goal_lst, 1 )
    assert [ x[ 0 ] for x in repaired_plan ] == [ "move", "stabilize", "finish_organize" ]


# after a failed move there can be too little time left, one more time unit is enough for a repair
# parameters: none
# returns: None
# assumptions: the old plan presses the button at 0 and moves from 0 to 1, 2 and 3 without waiting for longer than needed
# limitations: if the search does not end, neither does the test
def test_plan_repair_deadline_too_close():
    connections = [ (0, 1), (1, 0), (1, 2), (2, 1), (2, 3), (3, 2) ]
    # earliest_arrival is worked out from the maze and not by the planner: current_time, plus one for each move that is
    # left, plus one if the button has to be pressed again
    for gate, open_time, current_time, old_loc, expected_loc, earliest_arrival in (
            # still at 0 at t=2 with three moves to go, or still at 1 at t=3 with two moves to go
            ((2, 3), 10, 2, 0, 1, 5),
            ((2, 3), 10, 3, 1, 2, 5),
            # the gate has closed again, so pressing the button takes one more time unit
            ((0, 1), 0, 2, 0, 1, 6),
    ):
        for deadline in (earliest_arrival - 1, earliest_arrival):
            planner, value_chronicle = plan_trip( connections, [ gate ], 3, open_time=open_time, deadline=deadline )
            nodes = planner.sol_tree.nodes
            goal_lst = [
                nodes[ x ][ "info" ] for x in planner.sol_tree.successors( 0 ) if nodes[ x ][ "type" ] == "G"
            ]
            # the agent is still where the failed move started
            observation_lst = [ ("at", old_loc, True), ("at", expected_loc, False) ]
            old_schedule, old_plan = { **planner.schedule_dict }, [ *planner.sol_plan ]
            repaired_plan = planner.plan_repair( current_time, observation_lst )
            if deadline < earliest_arrival:
                assert repaired_plan is None
                # a failed repair puts the old plan back
                assert planner.schedule_dict == old_schedule and planner.sol_plan == old_plan
            else:
                assert_valid_repair( planner, repaired_plan, value_chronicle, goal_lst, current_time )


# a failed repair leaves the old plan as it was, so the repair can be tried again with the missing observation
# parameters: none
# returns: None
# assumptions: the old plan moves from 0 to 1 at t=1, and this move fails
# limitations: only one goal and one button
def test_plan_repair_again_after_none():
    connections = [ (0, 1), (1, 0), (1, 2), (2, 1), (2, 3), (3, 2) ]
    planner, value_chronicle = plan_trip( connections, [ (2, 3) ], 3, open_time=10, deadline=12 )
    nodes = planner.sol_tree.nodes
    goal_lst = [ nodes[ x ][ "info" ] for x in planner.sol_tree.successors( 0 ) if nodes[ x ][ "type" ] == "G" ]
    # without the second observation the agent seems to be at 0 and 1 at once, so it cannot move
    assert planner.plan_repair( 2, [ ("at", 0, True) ] ) is None
    assert planner.value_chronicle is value_chronicle
    repaired_plan = planner.plan_repair( 2, [ ("at", 0, True), ("at", 1, False) ] )
    assert_valid_repair( planner, repaired_plan, value_chronicle, goal_lst, 2 )


# a broken move has no other refinement, so the goal above it has to be undone too
# parameters: none
# returns: None
# assumptions: the first repair plans a move that the second observation makes impossible
# limitations: moving up one level is enough in both cases
def test_plan_repair_moves_up():
    connections = [ (0, 1), (1, 0), (1, 2), (2, 1), (2, 3), (3, 2) ]
    for trip, first_repair, second_repair in (
            # the agent should go from 1 back to 0 for the button, but is seen at 0 already
            (
                    dict( connections=connections, gates=[ (1, 2), (3, 2) ], goal_loc=3, open_time=3, deadline=12 ),
                    (1, [ ("is_open", (1, 2), False), ("is_open", (3, 2), False) ]),
                    (2, [ ("at", 0, True), ("at", 1, False) ]),
            ),
            # two input goals, and the move back to the button fails
            (
                    dict(
                            connections=connections[ :4 ], gates=[ (1, 2) ], goal_loc=1, open_time=3, deadline=8,
                            first_goal_loc=2,
                    ),
                    (2, [ ("is_open", (1, 2), False) ]),
                    (3, [ ("at", 1, True), ("at", 0, False) ]),
            ),
    ):
        planner, value_chronicle = plan_trip( **trip )
        nodes = planner.sol_tree.nodes
        goal_lst = [ nodes[ x ][ "info" ] for x in planner.sol_tree.successors( 0 ) if nodes[ x ][ "type" ] == "G" ]
        for current_time, observation_lst in (first_repair, second_repair):
            repaired_plan = planner.plan_repair( current_time, observation_lst )
            assert_valid_repair( planner, repaired_plan, value_chronicle, goal_lst, current_time )


# if no repair iteration works, every combination of levels is tried once, fewest levels first, and the plan is restored
# parameters:
#   monkeypatch: pytest fixture, used to make every repair iteration fail
# returns: None
# assumptions: both input goals still have a move to do at t=1, so both moves can be unrefined themselves
# limitations: does not check the order of sets with the same number of levels
def test_plan_repair_tries_all_combinations(monkeypatch):
    connections = [ (0, 1), (1, 0), (1, 2), (2, 1), (2, 3), (3, 2) ]
    planner, _ = plan_trip( connections, [ ], 1, deadline=12, first_goal_loc=3 )
    planner._prepare_repair( 1, [ ] )
    tree, nodes = planner.sol_tree, planner.sol_tree.nodes

    # the node itself and everything above it, without the root
    def way_up(node_id: int) -> List[ int ]:
        return [ ] if node_id == 0 else [ node_id, *way_up( next( tree.predecessors( node_id ) ) ) ]

    # one move below each input goal that has not started, with everything above it
    later_ids = [ x for x in nodes if nodes[ x ][ "type" ] == "A" and not nodes[ x ][ "started" ] ]
    goal_ids = [ x for x in tree.successors( 0 ) if nodes[ x ][ "type" ] == "G" ]
    ways = [ way_up( max( x for x in later_ids if way_up( x )[ -1 ] == goal_id ) ) for goal_id in goal_ids ]
    assert len( ways ) == 2 and all( len( x ) > 2 for x in ways )

    # changes the plan like a real iteration does, so that restoring it is checked too
    tried = [ ]
    unrefine_nodes = planner._unrefine_nodes

    def failed_iteration(node_ids: set) -> bool:
        tried.append( frozenset( node_ids ) )
        unrefine_nodes( node_ids )
        return False

    monkeypatch.setattr( planner, "_repair_iteration", failed_iteration )
    old_infos, old_schedule = { x: nodes[ x ][ "info" ] for x in nodes }, { **planner.schedule_dict }
    assert not planner._repair_loop( { way[ 0 ] for way in ways } )

    assert len( tried ) == len( { *tried } )
    assert { *tried } == { frozenset( x ) for x in product( *ways ) }
    level_counts = [ sum( way.index( x ) for way in ways for x in ids if x in way ) for ids in tried ]
    assert level_counts == sorted( level_counts )
    new_nodes = planner.sol_tree.nodes
    assert { x: new_nodes[ x ][ "info" ] for x in new_nodes } == old_infos
    assert planner.schedule_dict == old_schedule


# the subtree of an input goal and everything it added to the chronicle, to compare before and after a repair
# parameters:
#   planner: planner that has a plan
#   value_chronicle: its value chronicle
#   goal_id: id of the input goal
# returns: tuple of the nodes as {id: (type, info, name of the chosen method)}, and a list of (id, assertion or constraint)
# assumptions: none
# limitations: leaves out TOC nodes, because the order of time points can change in a repair
def kept_choice(planner: IPyHOP, value_chronicle: ButtonMazeValueChronicle, goal_id: int) -> Tuple[ Dict, List ]:
    nodes, state = planner.sol_tree.nodes, planner.state
    subtree = {
        x: (nodes[ x ][ "type" ], nodes[ x ][ "info" ], getattr( nodes[ x ].get( "selected_method" ), "__name__", None ))
        for x in { goal_id, *descendants( planner.sol_tree, goal_id ) } if nodes[ x ][ "type" ] != "TOC"
    }
    # the lists of ids run parallel to the assertions and constraints, the state holds how many are in effect
    owned_lst = [ *zip( planner.constraint_node_ids, value_chronicle.temporal_network.constraint_lst ) ]
    for owner_ids, assertions, counts in (
            (planner.change_node_ids, value_chronicle.changes, state.changes),
            (planner.persistence_node_ids, value_chronicle.persistences, state.persistences),
    ):
        for k, n in counts.items():
            owned_lst += zip( owner_ids[ k ][ :n ], assertions[ k ][ :n ] )
    return subtree, sorted( ((i, tuple( x )) for i, x in owned_lst if i in subtree), key=str )


# the first of two input goals breaks, what was chosen for the second one is kept
# parameters: none
# returns: None
# assumptions: the old plan passes the gate from 0 to 1 at t=1, so it is behind the agent at t=2
# limitations: only the first goal breaks, and the second one does not depend on how the first one is reached
def test_plan_repair_keeps_other_goal():
    gate = (0, 1)
    connections = [ gate, (1, 2), (2, 1), (2, 3), (3, 2), (3, 4), (4, 3) ]
    for first_goal_loc, goal_loc in ((2, 3), (2, 4), (3, 4), (3, 2), (2, 1)):
        planner, value_chronicle = plan_trip(
                connections, [ gate ], goal_loc, deadline=14, first_goal_loc=first_goal_loc,
        )
        nodes = planner.sol_tree.nodes
        first_id, second_id = (x for x in planner.sol_tree.successors( 0 ) if nodes[ x ][ "type" ] == "G")
        goal_lst = [ nodes[ first_id ][ "info" ], nodes[ second_id ][ "info" ] ]
        first_choice = kept_choice( planner, value_chronicle, first_id )
        second_choice = kept_choice( planner, value_chronicle, second_id )

        # the plan for the first goal counted on the gate staying open for longer
        repaired_plan = planner.plan_repair( 2, [ ("is_open", gate, False) ] )
        assert_valid_repair( planner, repaired_plan, value_chronicle, goal_lst, 2 )
        assert kept_choice( planner, value_chronicle, second_id ) == second_choice
        assert planner._unsupported_ids() == set()
        # the first goal really was planned again
        assert kept_choice( planner, value_chronicle, first_id ) != first_choice


# the first way found to repair a goal takes away what a kept move needs, so the search has to go on
# parameters:
#   monkeypatch: pytest fixture, used to record what the check for kept choices finds for each result
# returns: None
# assumptions: the old plan goes 0, 1, 4, 2, 3 and presses Blue at 4 at t=3
#   methods that press no button are tried first, so the detour over 5 is found before pressing Blue again
# limitations: none
def test_plan_repair_rejects_unsupported(monkeypatch):
    # Blue opens the short way from 4 to 2 and the only way from 2 to 3
    red_gate, blue_gates = (0, 1), ((4, 2), (2, 3))
    planner, value_chronicle = plan_trip(
            [ red_gate, (1, 4), (4, 2), (4, 5), (5, 2), (2, 3) ], [ red_gate ], 3, open_time=20, deadline=8,
            blue_gates=blue_gates, blue_loc=4, first_goal_loc=2,
    )
    nodes = planner.sol_tree.nodes
    first_id, second_id = (x for x in planner.sol_tree.successors( 0 ) if nodes[ x ][ "type" ] == "G")
    goal_lst = [ nodes[ first_id ][ "info" ], nodes[ second_id ][ "info" ] ]
    second_choice = kept_choice( planner, value_chronicle, second_id )
    unsupported_moves: List[ set ] = [ ]
    original_unsupported_ids = IPyHOP._unsupported_ids

    def remembered_unsupported_ids(self) -> set:
        unsupported_ids = original_unsupported_ids( self )
        unsupported_moves.append( { nodes[ x ][ "info" ][ 2: ] for x in unsupported_ids } )
        return unsupported_ids

    monkeypatch.setattr( IPyHOP, "_unsupported_ids", remembered_unsupported_ids )
    repaired_plan = planner.plan_repair( 2, [ ("is_open", red_gate, False) ] )
    # without Blue the kept move from 2 to 3 is not possible, only the last result has everything it needs
    assert len( unsupported_moves ) > 1
    assert all( x == { (2, 3) } for x in unsupported_moves[ :-1 ] ) and unsupported_moves[ -1 ] == set()
    assert_valid_repair( planner, repaired_plan, value_chronicle, goal_lst, 2 )
    assert ("press_button", "Blue") in { (x[ 0 ], x[ 2 ]) for x in repaired_plan }
    assert kept_choice( planner, value_chronicle, second_id ) == second_choice


# unrefines nodes after _prepare_repair and checks that the planner's data still fits together
# parameters:
#   planner: planner after _prepare_repair
#   value_chronicle: its value chronicle
#   node_ids: ids of the nodes to unrefine
# returns: ids of the nodes that were unrefined, raises AssertionError on the first problem found
# assumptions: none
# limitations: does not check whether what is kept is still supported
def assert_unrefined(planner: IPyHOP, value_chronicle: ButtonMazeValueChronicle, node_ids: set) -> set:
    # assertions that belong to the root or a started action, which are protected
    def protected() -> List:
        return [
            x for owner_ids, assertions in (
                (planner.change_node_ids, value_chronicle.changes),
                (planner.persistence_node_ids, value_chronicle.persistences),
            ) for k in assertions for i, x in zip( owner_ids[ k ], assertions[ k ] ) if is_protected( planner, i )
        ]

    old_protected = protected()
    unrefined_ids = planner._unrefine_nodes( node_ids )
    # what removed nodes added and has happened is protected from now on as well
    assert { *old_protected } <= { *protected() }

    # unrefined nodes are open, have nothing below them and own nothing
    nodes, state = planner.sol_tree.nodes, planner.state
    assert all( nodes[ x ][ "status" ] == "O" and not [ *planner.sol_tree.successors( x ) ] for x in unrefined_ids )
    owner_ids = { *planner.constraint_node_ids }
    for ids in (planner.change_node_ids, planner.persistence_node_ids):
        owner_ids.update( x for k in ids for x in ids[ k ] )
    assert owner_ids <= { *nodes } - unrefined_ids

    # the network, the order, the schedule and the TOC nodes all have the same time points
    stn: TemporalNetwork = value_chronicle.temporal_network
    assert { *stn.min_stn.nodes } == { *planner.schedule_dict } == { *state.t_ordered, *state.t_unordered }
    for status, time_points in (("C", state.t_ordered), ("O", state.t_unordered)):
        assert sorted( time_points ) == sorted(
                nodes[ x ][ "info" ][ 1 ] for x in nodes
                if nodes[ x ][ "type" ] == "TOC" and nodes[ x ][ "status" ] == status
        )
    assert state.temporal_constraints == len( stn.constraint_lst ) == len( planner.constraint_node_ids )
    for k, n in state.changes.items():
        assert n == len( value_chronicle.changes[ k ] ) == len( planner.change_node_ids[ k ] )
    for k, n in state.persistences.items():
        assert n == len( value_chronicle.persistences[ k ] ) == len( planner.persistence_node_ids[ k ] )
    return unrefined_ids


# an unrefined goal is only bound by its deadline, although it was reached before the gate closed in the old plan
# parameters: none
# returns: None
# assumptions: the plan presses the button at 0, so the gate is open from 1 to 9 and closed again at 10
# limitations: none
def test_unrefine_original_goal():
    gate = (0, 1)
    planner, value_chronicle = plan_trip( [ gate, (1, 2), (2, 3) ], [ gate ], 3, open_time=8, deadline=12 )
    nodes = planner.sol_tree.nodes
    goal_id = next( x for x in planner.sol_tree.successors( 0 ) if nodes[ x ][ "type" ] == "G" )
    goal_time_point = nodes[ goal_id ][ "info" ][ 0 ]
    assert planner._prepare_repair( 2, [ ] ) == set()
    # still tied to the last move, which arrives at 4
    assert value_chronicle.temporal_network.get_offset_bounds( 0, goal_time_point )[ 1 ] == 4
    assert assert_unrefined( planner, value_chronicle, { goal_id } ) == { goal_id }
    assert value_chronicle.temporal_network.get_offset_bounds( 0, goal_time_point )[ 1 ] == 12
    # the button was already pressed, so the gate still closes at the same time
    time_of = planner.schedule_dict
    closing = { x[ 0 ] for x in value_chronicle.changes[ "is_open" ] if x[ 0 ] != 0 and not x[ -1 ] }
    assert { time_of[ x ] for x in closing } == { 10 }
    assert all( value_chronicle.temporal_network.get_offset_bounds( 0, x ) == (10, 10) for x in closing )


# started actions are replaced by their parent, and nodes below another chosen one are left out
# parameters: none
# returns: None
# assumptions: the plan presses the button at 0 and moves at 1, 2 and 3, so the gate is open from 1 to 9
# limitations: none
def test_unrefine_chosen_nodes():
    gate = (0, 1)
    # what to unrefine, by the move or its parent goal, and whether that parent goal is the expected result
    for move, use_parent, add_original_goal, expect_parent in (
            ((1, 2), False, False, True),
            ((2, 3), False, False, False),
            ((2, 3), True, False, True),
            ((2, 3), True, True, False),
    ):
        planner, value_chronicle = plan_trip( [ gate, (1, 2), (2, 3) ], [ gate ], 3, open_time=8, deadline=12 )
        nodes = planner.sol_tree.nodes
        original_goal_id = next( x for x in planner.sol_tree.successors( 0 ) if nodes[ x ][ "type" ] == "G" )
        move_id = next( x for x in nodes if nodes[ x ][ "type" ] == "A" and nodes[ x ][ "info" ][ 2: ] == move )
        parent_id = next( planner.sol_tree.predecessors( move_id ) )
        node_ids = { parent_id if use_parent else move_id } | ({ original_goal_id } if add_original_goal else set())
        planner._prepare_repair( 2, [ ] )
        expected_id = original_goal_id if add_original_goal else parent_id if expect_parent else move_id
        assert assert_unrefined( planner, value_chronicle, node_ids ) == { expected_id }
        if expect_parent:
            # kept nodes use the time point of this goal too, so it still has to come before the gate starts to close at 9
            goal_time_point = nodes[ parent_id ][ "info" ][ 0 ]
            assert value_chronicle.temporal_network.get_offset_bounds( 0, goal_time_point )[ 1 ] == 8


# a kept action starts at a time point that an unrefined goal introduced, and kept assertions stay protected
# parameters:
#   monkeypatch: pytest fixture, used to get the planner of the test with two patients
# returns: None
# assumptions: in the plan for two patients, some action starts at a time point introduced for another goal
# limitations: only unrefines the first goal for which this is the case
def test_unrefine_keeps_used_time_points(monkeypatch):
    planners: List[ IPyHOP ] = [ ]
    original_plan = IPyHOP.plan

    def remembered_plan(self, *args, **kwargs):
        planners.append( self )
        return original_plan( self, *args, **kwargs )

    monkeypatch.setattr( IPyHOP, "plan", remembered_plan )
    test_2_buttons_2_patients()
    planner = planners[ 0 ]
    value_chronicle = planner.value_chronicle
    stn: TemporalNetwork = value_chronicle.temporal_network
    planner._prepare_repair( 3, [ ] )
    nodes = planner.sol_tree.nodes

    # time points introduced below a goal at which an action from elsewhere starts
    def shared_time_points(goal_id: int) -> set:
        below = descendants( planner.sol_tree, goal_id )
        starts = { nodes[ x ][ "info" ][ 1 ][ 0 ] for x in nodes if nodes[ x ][ "type" ] == "A" and x not in below }
        return starts & { nodes[ x ][ "info" ][ 1 ] for x in below if nodes[ x ][ "type" ] == "TOC" }

    goal_id = next( x for x in nodes if nodes[ x ][ "type" ] == "G" and shared_time_points( x ) )
    kept_time_points = shared_time_points( goal_id )
    assert_unrefined( planner, value_chronicle, { goal_id } )
    assert kept_time_points <= { *planner.state.t_unordered }

    # kept assertions as (start, end, fact, bool), a change starts and ends at the same time point
    kept_lst = [ (x[ 0 ], x[ 0 ], x[ 1:-1 ], x[ -1 ]) for v in value_chronicle.changes.values() for x in v ]
    kept_lst += [ (x[ 0 ], x[ 1 ], x[ 2:-1 ], x[ -1 ]) for v in value_chronicle.persistences.values() for x in v ]
    contradictions = [
        (x, y) for i, x in enumerate( kept_lst ) for y in kept_lst[ i + 1: ] if x[ 2 ] == y[ 2 ] and x[ 3 ] != y[ 3 ]
    ]
    assert contradictions
    assert all(
            stn.is_strictly_less_than( x[ 1 ], y[ 0 ] ) or stn.is_strictly_less_than( y[ 1 ], x[ 0 ] )
            for x, y in contradictions
    )


# a move loses its support if the change that brings the agent to its start is taken away
# parameters: none
# returns: None
# assumptions: the plan presses the button at 0 and then moves from 0 to 1, 2 and 3
# limitations: takes the change out of the chronicle directly, instead of repairing the plan
def test_unsupported_move():
    planner, value_chronicle = plan_trip( [ (0, 1), (1, 2), (2, 3) ], [ (0, 1) ], 3 )
    # everything in a valid plan is supported
    assert planner._unsupported_ids() == set()

    # the arrival is listed twice, once for the move and once for its TSA node, so take out both
    arrival = ("at", 1, True)
    kept_lst = [
        x for x in zip( planner.change_node_ids[ "at" ], value_chronicle.changes[ "at" ] ) if x[ 1 ][ 1: ] != arrival
    ]
    assert len( kept_lst ) < planner.state.changes[ "at" ]
    # the ids run parallel to the changes, and the state holds how many are in effect
    planner.change_node_ids[ "at" ] = [ x[ 0 ] for x in kept_lst ]
    value_chronicle.changes[ "at" ][ : ] = [ x[ 1 ] for x in kept_lst ]
    planner.state.changes[ "at" ] = len( kept_lst )

    # only the move that starts at 1 needs this arrival, the next one is supported by the arrival at 2
    nodes = planner.sol_tree.nodes
    assert { nodes[ x ][ "info" ][ 2: ] for x in planner._unsupported_ids() } == { (1, 2) }


# empty
def test_empty():
    patients = [ Patient( x ) for x in [ "Blue", "Purple", "Pink" ] ]
    locations = [ Location( x ) for x in range( 9 ) ]
    connections = OrderedSet(
            [
                (locations[ 0 ], locations[ 1 ]), (locations[ 1 ], locations[ 0 ]),
                (locations[ 0 ], locations[ 3 ]), (locations[ 3 ], locations[ 0 ]),
                (locations[ 1 ], locations[ 2 ]), (locations[ 2 ], locations[ 1 ]),
                (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
                (locations[ 2 ], locations[ 5 ]), (locations[ 5 ], locations[ 2 ]),
                (locations[ 3 ], locations[ 6 ]), (locations[ 6 ], locations[ 3 ]),
                (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
                (locations[ 5 ], locations[ 8 ]), (locations[ 8 ], locations[ 5 ]),
                (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
            ],
    )
    buttons = [ Button( x ) for x in [ "Green", "Red", "Orange" ] ]
    button_at = {
        buttons[ 0 ]: locations[ 3 ],
        buttons[ 1 ]: locations[ 1 ],
        buttons[ 2 ]: locations[ 5 ],
    }
    is_gated = { k: False for k in connections }
    gated_connections = [
        (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
        (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
        (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
    ]
    for connection in gated_connections:
        is_gated[ connection ] = True

    patient_stabilization_limit = {
        patients[ 0 ]: 20,
        patients[ 1 ]: 17,
        patients[ 2 ]: 12,
    }
    opened_by = dict()
    # opens = { k: [ ] for k in buttons }
    for i in range( len( gated_connections ) ):
        connection = gated_connections[ i ]
        button = buttons[ i // 2 ]
        opened_by[ connection ] = button

    open_time = {
        buttons[ 0 ]: 11,
        buttons[ 1 ]: 11,
        buttons[ 2 ]: 8,
    }

    patient_at = {
        patients[ 0 ]: locations[ 0 ],
        patients[ 1 ]: locations[ 4 ],
        patients[ 2 ]: locations[ 8 ],
    }
    rigid_relations = ButtonMazeRigidRelations(
            button_at, connections, is_gated,
            patient_stabilization_limit, opened_by, open_time, patient_at, )

    stn: TemporalNetwork = TemporalNetwork(
            t_min=0, t_max=max( patient_stabilization_limit.values() ) + max( open_time.values() ) + 1,
    )

    t_s, t_0, t_1, t_e = stn.get_n_new_time_point_labels( 4 )
    stn.add_temporal_constraints_from(
            [
                (t_0, "==", t_s, 1),
                (t_1, "==", t_0, open_time[ buttons[ 0 ] ]),
                (t_e, "==", t_1, 1),
            ],
    )

    goal_lst: List[ TemporalGoal | MoveCall | StabilizeCall | PressButtonCall ] = [

    ]
    changes: Dict[ str, List[ ObjectVarChange ] ] = {
        "at":        [ (t_s, "at", button_at[ buttons[ 0 ] ], True) ],
        "is_open":   [ ],
        "is_stable": [ ],
        "is_organized": [ ],
    }
    t_ordered: List[ int ] = [ t_s, ]
    t_unordered: List[ int ] = [ t_0, t_1, t_e ]
    persistences: Dict[ str, List[ ObjectVarPersistence ] ] = {
        "at":        [ ],
        "is_open":   [ ],
        "is_stable": [ ],
        "is_organized": [ ],
    }

    domain_objects: Dict[ str, Collection ] = {
        "locations":   locations,
        "connections": connections,
        "patients":    patients,
        "buttons":     buttons,
    }
    reference_chronicle, value_chronicle = make_button_maze_chronicle_pair(
            t_ordered,
            t_unordered,
            changes,
            persistences,
            stn,
            domain_objects,
            rigid_relations,
    )
    planner = IPyHOP( temporal_methods_instance, temporal_actions_instance, verbose=3 )
    sol_plan = planner.plan(
            reference_chronicle, goal_lst, methods=temporal_methods_instance,
            actions=temporal_actions_instance,
            value_chronicle=value_chronicle,
    )
    assert sol_plan == [ ]


# action
def test_button():
    patients = [ Patient( x ) for x in [ "Blue", "Purple", "Pink" ] ]
    locations = [ Location( x ) for x in range( 9 ) ]
    connections = OrderedSet(
            [
                (locations[ 0 ], locations[ 1 ]), (locations[ 1 ], locations[ 0 ]),
                (locations[ 0 ], locations[ 3 ]), (locations[ 3 ], locations[ 0 ]),
                (locations[ 1 ], locations[ 2 ]), (locations[ 2 ], locations[ 1 ]),
                (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
                (locations[ 2 ], locations[ 5 ]), (locations[ 5 ], locations[ 2 ]),
                (locations[ 3 ], locations[ 6 ]), (locations[ 6 ], locations[ 3 ]),
                (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
                (locations[ 5 ], locations[ 8 ]), (locations[ 8 ], locations[ 5 ]),
                (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
            ],
    )
    buttons = [ Button( x ) for x in [ "Green", "Red", "Orange" ] ]
    button_at = {
        buttons[ 0 ]: locations[ 3 ],
        buttons[ 1 ]: locations[ 1 ],
        buttons[ 2 ]: locations[ 5 ],
    }
    is_gated = { k: False for k in connections }
    gated_connections = [
        (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
        (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
        (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
    ]
    for connection in gated_connections:
        is_gated[ connection ] = True

    patient_stabilization_limit = {
        patients[ 0 ]: 20,
        patients[ 1 ]: 17,
        patients[ 2 ]: 12,
    }
    opened_by = dict()
    # opens = { k: [ ] for k in buttons }
    for i in range( len( gated_connections ) ):
        connection = gated_connections[ i ]
        button = buttons[ i // 2 ]
        opened_by[ connection ] = button

    open_time = {
        buttons[ 0 ]: 11,
        buttons[ 1 ]: 11,
        buttons[ 2 ]: 8,
    }

    patient_at = {
        patients[ 0 ]: locations[ 0 ],
        patients[ 1 ]: locations[ 4 ],
        patients[ 2 ]: locations[ 8 ],
    }
    rigid_relations = ButtonMazeRigidRelations(
            button_at, connections, is_gated,
            patient_stabilization_limit, opened_by, open_time, patient_at, )

    stn: TemporalNetwork = TemporalNetwork(
            t_min=0, t_max=max( patient_stabilization_limit.values() ) + max( open_time.values() ) + 1,
    )

    t_s, t_0, t_1, t_e = stn.get_n_new_time_point_labels( 4 )
    stn.add_temporal_constraints_from(
            [
                (t_0, "==", t_s, 1),
                (t_1, "==", t_0, open_time[ buttons[ 0 ] ]),
                (t_e, "==", t_1, 1),
            ],
    )

    goal_lst: List[ TemporalGoal | MoveCall | StabilizeCall | PressButtonCall ] = [
        ("press_button", (t_s, t_0, t_1, t_e), buttons[ 0 ]),
    ]
    changes: Dict[ str, List[ ObjectVarChange ] ] = {
        "at":        [ (t_s, "at", button_at[ buttons[ 0 ] ], True) ],
        "is_open":   [ ],
        "is_stable": [ ],
        "is_organized": [ ],
    }
    t_ordered: List[ int ] = [ t_s, ]
    t_unordered: List[ int ] = [ t_0, t_1, t_e ]
    persistences: Dict[ str, List[ ObjectVarPersistence ] ] = {
        "at":        [ ],
        "is_open":   [ ],
        "is_stable": [ ],
        "is_organized": [ ],
    }

    domain_objects: Dict[ str, Collection ] = {
        "locations":   locations,
        "connections": connections,
        "patients":    patients,
        "buttons":     buttons,
    }
    reference_chronicle, value_chronicle = make_button_maze_chronicle_pair(
            t_ordered,
            t_unordered,
            changes,
            persistences,
            stn,
            domain_objects,
            rigid_relations,
    )
    planner = IPyHOP( temporal_methods_instance, temporal_actions_instance, verbose=3 )
    sol_plan = planner.plan(
            reference_chronicle, goal_lst, methods=temporal_methods_instance,
            actions=temporal_actions_instance,
            value_chronicle=value_chronicle,
    )
    assert sol_plan == [
        ('press_button', (0, 1, 1 + open_time[ buttons[ 0 ] ], 2 + open_time[ buttons[ 0 ] ]), buttons[ 0 ]),
    ]


def test_move():
    patients = [ Patient( x ) for x in [ "Blue", "Purple", "Pink" ] ]
    locations = [ Location( x ) for x in range( 9 ) ]
    start_loc = locations[ 0 ]
    end_loc = locations[ 1 ]
    connections = OrderedSet(
            [
                (locations[ 0 ], locations[ 1 ]), (locations[ 1 ], locations[ 0 ]),
                (locations[ 0 ], locations[ 3 ]), (locations[ 3 ], locations[ 0 ]),
                (locations[ 1 ], locations[ 2 ]), (locations[ 2 ], locations[ 1 ]),
                (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
                (locations[ 2 ], locations[ 5 ]), (locations[ 5 ], locations[ 2 ]),
                (locations[ 3 ], locations[ 6 ]), (locations[ 6 ], locations[ 3 ]),
                (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
                (locations[ 5 ], locations[ 8 ]), (locations[ 8 ], locations[ 5 ]),
                (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
            ],
    )
    buttons = [ Button( x ) for x in [ "Green", "Red", "Orange" ] ]
    button_at = {
        buttons[ 0 ]: locations[ 3 ],
        buttons[ 1 ]: locations[ 1 ],
        buttons[ 2 ]: locations[ 5 ],
    }
    is_gated = { k: False for k in connections }
    gated_connections = [
        (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
        (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
        (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
    ]
    for connection in gated_connections:
        is_gated[ connection ] = True

    patient_stabilization_limit = {
        patients[ 0 ]: 20,
        patients[ 1 ]: 17,
        patients[ 2 ]: 12,
    }
    opened_by = dict()
    # opens = { k: [ ] for k in buttons }
    for i in range( len( gated_connections ) ):
        connection = gated_connections[ i ]
        button = buttons[ i // 2 ]
        opened_by[ connection ] = button

    open_time = {
        buttons[ 0 ]: 11,
        buttons[ 1 ]: 11,
        buttons[ 2 ]: 8,
    }

    patient_at = {
        patients[ 0 ]: locations[ 0 ],
        patients[ 1 ]: locations[ 4 ],
        patients[ 2 ]: locations[ 8 ],
    }
    rigid_relations = ButtonMazeRigidRelations(
            button_at, connections, is_gated,
            patient_stabilization_limit, opened_by, open_time, patient_at, )

    stn: TemporalNetwork = TemporalNetwork(
            t_min=0, t_max=max( patient_stabilization_limit.values() ) + max( open_time.values() ) + 1,
    )

    t_s, t_e = stn.get_n_new_time_point_labels( 2 )
    stn.add_temporal_constraints_from(
            [
                (t_e, "==", t_s, 1),
            ],
    )

    goal_lst: List[ TemporalGoal | MoveCall | StabilizeCall | PressButtonCall ] = [
        ("move", (t_s, t_e), start_loc, end_loc),
    ]
    changes: Dict[ str, List[ ObjectVarChange ] ] = {
        "at":        [ (t_s, "at", start_loc, True) ],
        "is_open":   [ ],
        "is_stable": [ ],
        "is_organized": [ ],
    }
    t_ordered: List[ int ] = [ t_s, ]
    t_unordered: List[ int ] = [ t_e ]
    persistences: Dict[ str, List[ ObjectVarPersistence ] ] = {
        "at":        [ ],
        "is_open":   [ ],
        "is_stable": [ ],
        "is_organized": [ ],
    }

    domain_objects: Dict[ str, Collection ] = {
        "locations":   locations,
        "connections": connections,
        "patients":    patients,
        "buttons":     buttons,
    }
    reference_chronicle, value_chronicle = make_button_maze_chronicle_pair(
            t_ordered,
            t_unordered,
            changes,
            persistences,
            stn,
            domain_objects,
            rigid_relations,
    )
    planner = IPyHOP( temporal_methods_instance, temporal_actions_instance, verbose=3 )
    sol_plan = planner.plan(
            reference_chronicle, goal_lst, methods=temporal_methods_instance,
            actions=temporal_actions_instance,
            value_chronicle=value_chronicle,
    )
    assert sol_plan == [
        ('move', (0, 1), start_loc, end_loc),
    ]
    assert all(
            (x in value_chronicle.changes[ "at" ][ :planner.state.changes[ "at" ] + 1 ] for x in
                [ (1, "at", end_loc, True), (1, "at", start_loc, False) ]),
    )


def test_simple_navigate():
    patients = [ Patient( x ) for x in [ "Blue", "Purple", "Pink" ] ]
    locations = [ Location( x ) for x in range( 9 ) ]
    start_loc = locations[ 0 ]
    end_loc = locations[ 1 ]
    connections = OrderedSet(
            [
                (locations[ 0 ], locations[ 1 ]), (locations[ 1 ], locations[ 0 ]),
                (locations[ 0 ], locations[ 3 ]), (locations[ 3 ], locations[ 0 ]),
                (locations[ 1 ], locations[ 2 ]), (locations[ 2 ], locations[ 1 ]),
                (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
                (locations[ 2 ], locations[ 5 ]), (locations[ 5 ], locations[ 2 ]),
                (locations[ 3 ], locations[ 6 ]), (locations[ 6 ], locations[ 3 ]),
                (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
                (locations[ 5 ], locations[ 8 ]), (locations[ 8 ], locations[ 5 ]),
                (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
            ],
    )
    buttons = [ Button( x ) for x in [ "Green", "Red", "Orange" ] ]
    button_at = {
        buttons[ 0 ]: locations[ 3 ],
        buttons[ 1 ]: locations[ 1 ],
        buttons[ 2 ]: locations[ 5 ],
    }
    is_gated = { k: False for k in connections }
    gated_connections = [
        (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
        (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
        (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
    ]
    for connection in gated_connections:
        is_gated[ connection ] = True

    patient_stabilization_limit = {
        patients[ 0 ]: 20,
        patients[ 1 ]: 17,
        patients[ 2 ]: 12,
    }
    opened_by = dict()
    # opens = { k: [ ] for k in buttons }
    for i in range( len( gated_connections ) ):
        connection = gated_connections[ i ]
        button = buttons[ i // 2 ]
        opened_by[ connection ] = button

    open_time = {
        buttons[ 0 ]: 11,
        buttons[ 1 ]: 11,
        buttons[ 2 ]: 8,
    }

    patient_at = {
        patients[ 0 ]: locations[ 0 ],
        patients[ 1 ]: locations[ 4 ],
        patients[ 2 ]: locations[ 8 ],
    }
    rigid_relations = ButtonMazeRigidRelations(
            button_at, connections, is_gated,
            patient_stabilization_limit, opened_by, open_time, patient_at, )

    stn: TemporalNetwork = TemporalNetwork(
            t_min=0, t_max=max( patient_stabilization_limit.values() ) + max( open_time.values() ) + 1,
    )

    t_s, t_e = stn.get_n_new_time_point_labels( 2 )
    stn.add_temporal_constraints_from(
            [
                (t_e, "==", t_s, 1),
            ],
    )

    goal_lst: List[ TemporalGoal | MoveCall | StabilizeCall | PressButtonCall ] = [
        (t_e, "at", end_loc, True),
    ]
    changes: Dict[ str, List[ ObjectVarChange ] ] = {
        "at":        [ (t_s, "at", start_loc, True) ],
        "is_open":   [ ],
        "is_stable": [ ],
        "is_organized": [ ],
    }
    t_ordered: List[ int ] = [ t_s, ]
    t_unordered: List[ int ] = [ t_e ]
    persistences: Dict[ str, List[ ObjectVarPersistence ] ] = {
        "at":        [ ],
        "is_open":   [ ],
        "is_stable": [ ],
        "is_organized": [ ],
    }

    domain_objects: Dict[ str, Collection ] = {
        "locations":   locations,
        "connections": connections,
        "patients":    patients,
        "buttons":     buttons,
    }
    reference_chronicle, value_chronicle = make_button_maze_chronicle_pair(
            t_ordered,
            t_unordered,
            changes,
            persistences,
            stn,
            domain_objects,
            rigid_relations,
    )
    planner = IPyHOP( temporal_methods_instance, temporal_actions_instance, verbose=3 )
    sol_plan = planner.plan(
            reference_chronicle, goal_lst, methods=temporal_methods_instance,
            actions=temporal_actions_instance,
            value_chronicle=value_chronicle,
    )
    assert sol_plan == [
        ('move', (0, 1), start_loc, end_loc),
    ]


# stabilize
def test_stabilize():
    patients = [ Patient( x ) for x in [ "Blue", "Purple", "Pink" ] ]
    locations = [ Location( x ) for x in range( 9 ) ]
    start_loc = locations[ 0 ]
    end_loc = locations[ 1 ]
    connections = OrderedSet(
            [
                (locations[ 0 ], locations[ 1 ]), (locations[ 1 ], locations[ 0 ]),
                (locations[ 0 ], locations[ 3 ]), (locations[ 3 ], locations[ 0 ]),
                (locations[ 1 ], locations[ 2 ]), (locations[ 2 ], locations[ 1 ]),
                (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
                (locations[ 2 ], locations[ 5 ]), (locations[ 5 ], locations[ 2 ]),
                (locations[ 3 ], locations[ 6 ]), (locations[ 6 ], locations[ 3 ]),
                (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
                (locations[ 5 ], locations[ 8 ]), (locations[ 8 ], locations[ 5 ]),
                (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
            ],
    )
    buttons = [ Button( x ) for x in [ "Green", "Red", "Orange" ] ]
    button_at = {
        buttons[ 0 ]: locations[ 3 ],
        buttons[ 1 ]: locations[ 1 ],
        buttons[ 2 ]: locations[ 5 ],
    }
    is_gated = { k: False for k in connections }
    gated_connections = [
        (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
        (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
        (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
    ]
    for connection in gated_connections:
        is_gated[ connection ] = True

    patient_stabilization_limit = {
        patients[ 0 ]: 20,
        patients[ 1 ]: 17,
        patients[ 2 ]: 12,
    }
    opened_by = dict()
    # opens = { k: [ ] for k in buttons }
    for i in range( len( gated_connections ) ):
        connection = gated_connections[ i ]
        button = buttons[ i // 2 ]
        opened_by[ connection ] = button

    open_time = {
        buttons[ 0 ]: 11,
        buttons[ 1 ]: 11,
        buttons[ 2 ]: 8,
    }

    patient_at = {
        patients[ 0 ]: locations[ 0 ],
        patients[ 1 ]: locations[ 4 ],
        patients[ 2 ]: locations[ 8 ],
    }
    rigid_relations = ButtonMazeRigidRelations(
            button_at, connections, is_gated,
            patient_stabilization_limit, opened_by, open_time, patient_at, )

    stn: TemporalNetwork = TemporalNetwork(
            t_min=0, t_max=max( patient_stabilization_limit.values() ) + max( open_time.values() ) + 1,
    )

    t_s, t_e = stn.get_n_new_time_point_labels( 2 )
    stn.add_temporal_constraints_from(
            [
                (t_e, "==", t_s, 1),
            ],
    )

    goal_lst: List[ TemporalGoal | MoveCall | StabilizeCall | PressButtonCall ] = [
        (t_e, "is_stable", patients[ 0 ], True),
    ]
    changes: Dict[ str, List[ ObjectVarChange ] ] = {
        "at":        [ (t_s, "at", start_loc, True) ],
        "is_open":   [ ],
        "is_stable": [ ],
        "is_organized": [ ],
    }
    t_ordered: List[ int ] = [ t_s, ]
    t_unordered: List[ int ] = [ t_e ]
    persistences: Dict[ str, List[ ObjectVarPersistence ] ] = {
        "at":        [ ],
        "is_open":   [ ],
        "is_stable": [ ],
        "is_organized": [ ],
    }

    domain_objects: Dict[ str, Collection ] = {
        "locations":   locations,
        "connections": connections,
        "patients":    patients,
        "buttons":     buttons,
    }
    reference_chronicle, value_chronicle = make_button_maze_chronicle_pair(
            t_ordered,
            t_unordered,
            changes,
            persistences,
            stn,
            domain_objects,
            rigid_relations,
    )
    planner = IPyHOP( temporal_methods_instance, temporal_actions_instance, verbose=3 )
    sol_plan = planner.plan(
            reference_chronicle, goal_lst, methods=temporal_methods_instance,
            actions=temporal_actions_instance,
            value_chronicle=value_chronicle,
    )
    assert sol_plan == [
        ('stabilize', (0, 1), patients[ 0 ]),
    ]
    assert all(
            (x in value_chronicle.changes[ "is_stable" ][ :planner.state.changes[ "is_stable" ] + 1 ] for x in
                [ (1, "is_stable", patients[ 0 ], True) ]),
    )


# multi move
def test_long_navigate():
    patients = [ Patient( x ) for x in [ "Blue", "Purple", "Pink" ] ]
    locations = [ Location( x ) for x in range( 9 ) ]
    start_loc = locations[ 6 ]
    end_loc = locations[ 1 ]
    connections = OrderedSet(
            [
                (locations[ 0 ], locations[ 1 ]), (locations[ 1 ], locations[ 0 ]),
                (locations[ 0 ], locations[ 3 ]), (locations[ 3 ], locations[ 0 ]),
                (locations[ 1 ], locations[ 2 ]), (locations[ 2 ], locations[ 1 ]),
                (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
                (locations[ 2 ], locations[ 5 ]), (locations[ 5 ], locations[ 2 ]),
                (locations[ 3 ], locations[ 6 ]), (locations[ 6 ], locations[ 3 ]),
                (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
                (locations[ 5 ], locations[ 8 ]), (locations[ 8 ], locations[ 5 ]),
                (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
            ],
    )
    buttons = [ Button( x ) for x in [ "Green", "Red", "Orange" ] ]
    button_at = {
        buttons[ 0 ]: locations[ 3 ],
        buttons[ 1 ]: locations[ 1 ],
        buttons[ 2 ]: locations[ 5 ],
    }
    is_gated = { k: False for k in connections }
    gated_connections = [
        (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
        (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
        (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
    ]
    for connection in gated_connections:
        is_gated[ connection ] = True

    patient_stabilization_limit = {
        patients[ 0 ]: 20,
        patients[ 1 ]: 17,
        patients[ 2 ]: 12,
    }
    opened_by = dict()
    # opens = { k: [ ] for k in buttons }
    for i in range( len( gated_connections ) ):
        connection = gated_connections[ i ]
        button = buttons[ i // 2 ]
        opened_by[ connection ] = button

    open_time = {
        buttons[ 0 ]: 11,
        buttons[ 1 ]: 11,
        buttons[ 2 ]: 8,
    }

    patient_at = {
        patients[ 0 ]: locations[ 0 ],
        patients[ 1 ]: locations[ 4 ],
        patients[ 2 ]: locations[ 8 ],
    }
    rigid_relations = ButtonMazeRigidRelations(
            button_at, connections, is_gated,
            patient_stabilization_limit, opened_by, open_time, patient_at, )

    stn: TemporalNetwork = TemporalNetwork(
            t_min=0, t_max=3,
    )

    t_s, t_e = stn.get_n_new_time_point_labels( 2 )
    stn.add_temporal_constraints_from(
            [
                (t_e, ">", t_s, 0),
            ],
    )

    goal_lst: List[ TemporalGoal | MoveCall | StabilizeCall | PressButtonCall ] = [
        (t_e, "at", end_loc, True),
    ]
    changes: Dict[ str, List[ ObjectVarChange ] ] = {
        "at":        [ (t_s, "at", start_loc, True) ],
        "is_open":   [ ],
        "is_stable": [ ],
        "is_organized": [ ],
    }
    t_ordered: List[ int ] = [ t_s, ]
    t_unordered: List[ int ] = [ t_e ]
    persistences: Dict[ str, List[ ObjectVarPersistence ] ] = {
        "at":        [ ],
        "is_open":   [ ],
        "is_stable": [ ],
        "is_organized": [ ],
    }

    domain_objects: Dict[ str, Collection ] = {
        "locations":   locations,
        "connections": connections,
        "patients":    patients,
        "buttons":     buttons,
    }
    reference_chronicle, value_chronicle = make_button_maze_chronicle_pair(
            t_ordered,
            t_unordered,
            changes,
            persistences,
            stn,
            domain_objects,
            rigid_relations,
    )
    planner = IPyHOP( temporal_methods_instance, temporal_actions_instance, verbose=3 )
    sol_plan = planner.plan(
            reference_chronicle, goal_lst, methods=temporal_methods_instance,
            actions=temporal_actions_instance,
            value_chronicle=value_chronicle,
    )
    assert sol_plan == [
        ('move', (0, 1), start_loc, locations[ 3 ]), ('move', (1, 2), locations[ 3 ], locations[ 0 ]),
        ('move', (2, 3), locations[ 0 ], end_loc),
    ]


# move and stabilize
def test_move_and_stabilize():
    patients = [ Patient( x ) for x in [ "Blue", "Purple", "Pink" ] ]
    locations = [ Location( x ) for x in range( 9 ) ]
    start_loc = locations[ 6 ]
    target_patient = patients[ 0 ]
    connections = OrderedSet(
            [
                (locations[ 0 ], locations[ 1 ]), (locations[ 1 ], locations[ 0 ]),
                (locations[ 0 ], locations[ 3 ]), (locations[ 3 ], locations[ 0 ]),
                (locations[ 1 ], locations[ 2 ]), (locations[ 2 ], locations[ 1 ]),
                (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
                (locations[ 2 ], locations[ 5 ]), (locations[ 5 ], locations[ 2 ]),
                (locations[ 3 ], locations[ 6 ]), (locations[ 6 ], locations[ 3 ]),
                (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
                (locations[ 5 ], locations[ 8 ]), (locations[ 8 ], locations[ 5 ]),
                (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
            ],
    )
    buttons = [ Button( x ) for x in [ "Green", "Red", "Orange" ] ]
    button_at = {
        buttons[ 0 ]: locations[ 3 ],
        buttons[ 1 ]: locations[ 1 ],
        buttons[ 2 ]: locations[ 5 ],
    }
    is_gated = { k: False for k in connections }
    gated_connections = [
        (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
        (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
        (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
    ]
    for connection in gated_connections:
        is_gated[ connection ] = True

    patient_stabilization_limit = {
        patients[ 0 ]: 20,
        patients[ 1 ]: 17,
        patients[ 2 ]: 12,
    }
    opened_by = dict()
    # opens = { k: [ ] for k in buttons }
    for i in range( len( gated_connections ) ):
        connection = gated_connections[ i ]
        button = buttons[ i // 2 ]
        opened_by[ connection ] = button

    open_time = {
        buttons[ 0 ]: 11,
        buttons[ 1 ]: 11,
        buttons[ 2 ]: 8,
    }

    patient_at = {
        patients[ 0 ]: locations[ 0 ],
        patients[ 1 ]: locations[ 4 ],
        patients[ 2 ]: locations[ 8 ],
    }
    rigid_relations = ButtonMazeRigidRelations(
            button_at, connections, is_gated,
            patient_stabilization_limit, opened_by, open_time, patient_at, )

    stn: TemporalNetwork = TemporalNetwork(
            t_min=0, t_max=3,
    )

    t_s, t_e = stn.get_n_new_time_point_labels( 2 )
    stn.add_temporal_constraints_from(
            [
                (t_e, ">", t_s, 0),
                # (t_e, "<=", t_s, patient_stabilization_limit[ target_patient ]),
            ],
    )

    goal_lst: List[ TemporalGoal | MoveCall | StabilizeCall | PressButtonCall ] = [
        (t_e, "is_stable", target_patient, True),
    ]
    changes: Dict[ str, List[ ObjectVarChange ] ] = {
        "at":        [ (t_s, "at", start_loc, True) ],
        "is_open":   [ ],
        "is_stable": [ ],
        "is_organized": [ ],
    }
    t_ordered: List[ int ] = [ t_s, ]
    t_unordered: List[ int ] = [ t_e ]
    persistences: Dict[ str, List[ ObjectVarPersistence ] ] = {
        "at":        [ ],
        "is_open":   [ ],
        "is_stable": [ ],
        "is_organized": [ ],
    }

    domain_objects: Dict[ str, Collection ] = {
        "locations":   locations,
        "connections": connections,
        "patients":    patients,
        "buttons":     buttons,
    }
    reference_chronicle, value_chronicle = make_button_maze_chronicle_pair(
            t_ordered,
            t_unordered,
            changes,
            persistences,
            stn,
            domain_objects,
            rigid_relations,
    )
    planner = IPyHOP( temporal_methods_instance, temporal_actions_instance, verbose=3 )
    sol_plan = planner.plan(
            reference_chronicle, goal_lst, methods=temporal_methods_instance,
            actions=temporal_actions_instance,
            value_chronicle=value_chronicle,
    )
    assert sol_plan == [
        ('move', (0, 1), start_loc, locations[ 3 ]), ('move', (1, 2), locations[ 3 ], locations[ 0 ]),
        ('stabilize', (2, 3), target_patient),
    ]
# multi move with button
def test_button_navigate():
    patients = [ Patient( x ) for x in [ "Blue", "Purple", "Pink" ] ]
    locations = [ Location( x ) for x in range( 9 ) ]
    start_loc = locations[ 6 ]
    end_loc = locations[ 7 ]
    connections = OrderedSet(
            [
                (locations[ 0 ], locations[ 1 ]), (locations[ 1 ], locations[ 0 ]),
                (locations[ 0 ], locations[ 3 ]), (locations[ 3 ], locations[ 0 ]),
                (locations[ 1 ], locations[ 2 ]), (locations[ 2 ], locations[ 1 ]),
                # (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
                (locations[ 2 ], locations[ 5 ]), (locations[ 5 ], locations[ 2 ]),
                (locations[ 3 ], locations[ 6 ]), (locations[ 6 ], locations[ 3 ]),
                # (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
                (locations[ 5 ], locations[ 8 ]), (locations[ 8 ], locations[ 5 ]),
                (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
            ],
    )
    buttons = [ Button( x ) for x in [
        "Green",
        "Red",
        "Orange",
    ] ]
    button_at = {
        buttons[ 0 ]: locations[ 3 ],
        buttons[ 1 ]: locations[ 1 ],
        buttons[ 2 ]: locations[ 5 ],
    }
    is_gated = { k: False for k in connections }
    gated_connections = [
        (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
        (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
        (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
    ]
    for connection in gated_connections:
        is_gated[ connection ] = True

    patient_stabilization_limit = {
        patients[ 0 ]: 20,
        patients[ 1 ]: 17,
        patients[ 2 ]: 12,
    }
    opened_by = dict()
    # opens = { k: [ ] for k in buttons }
    for i in range( len( gated_connections ) ):
        connection = gated_connections[ i ]
        button = buttons[ i // 2 ]
        opened_by[ connection ] = button

    open_time = {
        # buttons[ 0 ]: 11,
        buttons[ 1 ]: 11,
        # buttons[ 2 ]: 8,
    }

    patient_at = {
        patients[ 0 ]: locations[ 0 ],
        patients[ 1 ]: locations[ 4 ],
        patients[ 2 ]: locations[ 8 ],
    }
    rigid_relations = ButtonMazeRigidRelations(
            button_at, connections, is_gated,
            patient_stabilization_limit, opened_by, open_time, patient_at, )

    stn: TemporalNetwork = TemporalNetwork(
            t_min=0, t_max=open_time[ buttons[ 1 ] ] + 7,
    )

    t_s, t_e = stn.get_n_new_time_point_labels( 2 )
    stn.add_temporal_constraints_from(
            [
                (t_e, ">", t_s, 0),
            ],
    )

    goal_lst: List[ TemporalGoal | MoveCall | StabilizeCall | PressButtonCall ] = [
        (t_e, "at", end_loc, True),
    ]
    changes: Dict[ str, List[ ObjectVarChange ] ] = {
        "at":        [ (t_s, "at", start_loc, True) ],
        "is_open":   [ ],
        "is_stable": [ ],
        "is_organized": [ ],
    }
    t_ordered: List[ int ] = [ t_s, ]
    t_unordered: List[ int ] = [ t_e ]
    persistences: Dict[ str, List[ ObjectVarPersistence ] ] = {
        "at":        [ ],
        "is_open":   [ ],
        "is_stable": [ ],
        "is_organized": [ ],
    }

    domain_objects: Dict[ str, Collection ] = {
        "locations":   locations,
        "connections": connections,
        "patients":    patients,
        "buttons":     buttons,
    }
    reference_chronicle, value_chronicle = make_button_maze_chronicle_pair(
            t_ordered,
            t_unordered,
            changes,
            persistences,
            stn,
            domain_objects,
            rigid_relations,
    )
    planner = IPyHOP( temporal_methods_instance, temporal_actions_instance, verbose=3 )
    sol_plan = planner.plan(
            reference_chronicle, goal_lst, methods=temporal_methods_instance,
            actions=temporal_actions_instance,
            value_chronicle=value_chronicle,
    )
    assert sol_plan == [
        ('move', (0, 1), 6, 3),
        ('move', (1, 2), 3, 0),
        ('move', (2, 3), 0, 1),
        ('press_button', (3, 4, 15, 16), 'Red'),
        ('move', (4, 5), 1, 2),
        ('move', (5, 6), 2, 5),
        ('move', (6, 7), 5, 8),
        ('move', (7, 8), 8, 7),
    ]


# single patient with button
def test_button_patient():
    patients = [ Patient( x ) for x in [ "Blue", "Purple", "Pink" ] ]
    locations = [ Location( x ) for x in range( 9 ) ]
    start_loc = locations[ 8 ]
    goal_patient = patients[ 1 ]
    connections = OrderedSet(
            [
                (locations[ 0 ], locations[ 1 ]), (locations[ 1 ], locations[ 0 ]),
                (locations[ 0 ], locations[ 3 ]), (locations[ 3 ], locations[ 0 ]),
                (locations[ 1 ], locations[ 2 ]), (locations[ 2 ], locations[ 1 ]),
                (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
                (locations[ 2 ], locations[ 5 ]), (locations[ 5 ], locations[ 2 ]),
                (locations[ 3 ], locations[ 6 ]), (locations[ 6 ], locations[ 3 ]),
                # (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
                (locations[ 5 ], locations[ 8 ]), (locations[ 8 ], locations[ 5 ]),
                # (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
            ],
    )
    buttons = [ Button( x ) for x in [
        "Green",
        "Red",
        "Orange",
    ] ]
    button_at = {
        buttons[ 0 ]: locations[ 3 ],
        buttons[ 1 ]: locations[ 1 ],
        buttons[ 2 ]: locations[ 5 ],
    }
    is_gated = { k: False for k in connections }
    gated_connections = [
        (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
        (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
        (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
    ]
    for connection in gated_connections:
        is_gated[ connection ] = True

    patient_stabilization_limit = {
        patients[ 0 ]: 20,
        patients[ 1 ]: 17,
        patients[ 2 ]: 12,
    }
    opened_by = dict()
    # opens = { k: [ ] for k in buttons }
    for i in range( len( gated_connections ) ):
        connection = gated_connections[ i ]
        button = buttons[ i // 2 ]
        opened_by[ connection ] = button

    open_time = {
        # buttons[ 0 ]: 11,
        # buttons[ 1 ]: 11,
        buttons[ 2 ]: 8,
    }

    patient_at = {
        patients[ 0 ]: locations[ 0 ],
        patients[ 1 ]: locations[ 4 ],
        patients[ 2 ]: locations[ 8 ],
    }
    rigid_relations = ButtonMazeRigidRelations(
            button_at, connections, is_gated,
            patient_stabilization_limit, opened_by, open_time, patient_at, )

    stn: TemporalNetwork = TemporalNetwork(
            t_min=0, t_max=open_time[ buttons[ 2 ] ] + 9,
    )

    t_s, t_e = stn.get_n_new_time_point_labels( 2 )
    stn.add_temporal_constraints_from(
            [
                (t_e, ">", t_s, 0),
            ],
    )

    goal_lst: List[ TemporalGoal | MoveCall | StabilizeCall | PressButtonCall ] = [
        (t_e, "is_stable", goal_patient, True),
    ]
    changes: Dict[ str, List[ ObjectVarChange ] ] = {
        "at":        [ (t_s, "at", start_loc, True) ],
        "is_open":   [ ],
        "is_stable": [ ],
        "is_organized": [ ],
    }
    t_ordered: List[ int ] = [ t_s, ]
    t_unordered: List[ int ] = [ t_e ]
    persistences: Dict[ str, List[ ObjectVarPersistence ] ] = {
        "at":        [ ],
        "is_open":   [ ],
        "is_stable": [ ],
        "is_organized": [ ],
    }

    domain_objects: Dict[ str, Collection ] = {
        "locations":   locations,
        "connections": connections,
        "patients":    patients,
        "buttons":     buttons,
    }
    reference_chronicle, value_chronicle = make_button_maze_chronicle_pair(
            t_ordered,
            t_unordered,
            changes,
            persistences,
            stn,
            domain_objects,
            rigid_relations,
    )
    planner = IPyHOP( temporal_methods_instance, temporal_actions_instance, verbose=3 )
    sol_plan = planner.plan(
            reference_chronicle, goal_lst, methods=temporal_methods_instance,
            actions=temporal_actions_instance,
            value_chronicle=value_chronicle,
    )
    print( sol_plan )


# multiple patient without button
def test_multi_patient():
    patients = [ Patient( x ) for x in [ "Blue", "Purple", "Pink" ] ]
    locations = [ Location( x ) for x in range( 9 ) ]
    start_loc = locations[ 6 ]
    connections = OrderedSet(
            [
                (locations[ 0 ], locations[ 1 ]), (locations[ 1 ], locations[ 0 ]),
                (locations[ 0 ], locations[ 3 ]), (locations[ 3 ], locations[ 0 ]),
                (locations[ 1 ], locations[ 2 ]), (locations[ 2 ], locations[ 1 ]),
                (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
                (locations[ 2 ], locations[ 5 ]), (locations[ 5 ], locations[ 2 ]),
                (locations[ 3 ], locations[ 6 ]), (locations[ 6 ], locations[ 3 ]),
                (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
                (locations[ 5 ], locations[ 8 ]), (locations[ 8 ], locations[ 5 ]),
                (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
            ],
    )
    buttons = [ Button( x ) for x in [
        "Green",
        "Red",
        "Orange",
    ] ]
    button_at = {
        buttons[ 0 ]: locations[ 3 ],
        buttons[ 1 ]: locations[ 1 ],
        buttons[ 2 ]: locations[ 5 ],
    }
    is_gated = { k: False for k in connections }
    gated_connections = [
        # (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
        # (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
        # (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
    ]
    for connection in gated_connections:
        is_gated[ connection ] = True

    patient_stabilization_limit = {
        patients[ 0 ]: 20,
        patients[ 1 ]: 17,
        patients[ 2 ]: 12,
    }
    opened_by = dict()
    # opens = { k: [ ] for k in buttons }
    for i in range( len( gated_connections ) ):
        connection = gated_connections[ i ]
        button = buttons[ i // 2 ]
        opened_by[ connection ] = button

    open_time = {
        buttons[ 0 ]: 11,
        buttons[ 1 ]: 11,
        buttons[ 2 ]: 8,
    }

    patient_at = {
        patients[ 0 ]: locations[ 0 ],
        patients[ 1 ]: locations[ 4 ],
        patients[ 2 ]: locations[ 8 ],
    }
    rigid_relations = ButtonMazeRigidRelations(
            button_at, connections, is_gated,
            patient_stabilization_limit, opened_by, open_time, patient_at, )

    stn: TemporalNetwork = TemporalNetwork(
            t_min=0,
            t_max=max( patient_stabilization_limit.values() ),
    )

    t_s, t_e = stn.get_n_new_time_point_labels( 2 )
    stn.add_temporal_constraints_from(
            [
                (t_e, "<=", t_s, max( patient_stabilization_limit.values() )),
                (t_e, ">", t_s, 0),
            ],
    )

    goal_lst: List[ TemporalGoal | MoveCall | StabilizeCall | PressButtonCall ] = [
        (t_e, "is_organized", True)
    ]
    changes: Dict[ str, List[ ObjectVarChange ] ] = {
        "at":        [ (t_s, "at", start_loc, True) ],
        "is_open":   [ ],
        "is_stable": [ ],
        "is_organized": [ ],
    }
    t_ordered: List[ int ] = [ t_s, ]
    t_unordered: List[ int ] = [ t_e, ]
    persistences: Dict[ str, List[ ObjectVarPersistence ] ] = {
        "at":        [ ],
        "is_open":   [ ],
        "is_stable": [ ],
        "is_organized": [ ],
    }

    domain_objects: Dict[ str, Collection ] = {
        "locations":   locations,
        "connections": connections,
        "patients":    patients,
        "buttons":     buttons,
    }
    reference_chronicle, value_chronicle = make_button_maze_chronicle_pair(
            t_ordered,
            t_unordered,
            changes,
            persistences,
            stn,
            domain_objects,
            rigid_relations,
    )
    planner = IPyHOP( temporal_methods_instance, temporal_actions_instance, verbose=3 )
    sol_plan = planner.plan(
            reference_chronicle, goal_lst, methods=temporal_methods_instance,
            actions=temporal_actions_instance,
            value_chronicle=value_chronicle,
    )
    assert_valid_plan(
            planner, sol_plan, reference_chronicle, value_chronicle, goal_lst, reference_chronicle.t_ordered[ -1 ],
    )


# multiple patient with button
def test_button_one_patient():
    patients = [ Patient( x ) for x in [
        # "Blue",
        "Purple",
        # "Pink"
    ] ]
    locations = [ Location( x ) for x in range( 9 ) ]
    start_loc = locations[ 6 ]
    connections = OrderedSet(
            [
                (locations[ 0 ], locations[ 1 ]), (locations[ 1 ], locations[ 0 ]),
                (locations[ 0 ], locations[ 3 ]), (locations[ 3 ], locations[ 0 ]),
                (locations[ 1 ], locations[ 2 ]), (locations[ 2 ], locations[ 1 ]),
                (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
                (locations[ 2 ], locations[ 5 ]), (locations[ 5 ], locations[ 2 ]),
                (locations[ 3 ], locations[ 6 ]), (locations[ 6 ], locations[ 3 ]),
                # (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
                (locations[ 5 ], locations[ 8 ]), (locations[ 8 ], locations[ 5 ]),
                # (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
            ],
    )
    buttons = [ Button( x ) for x in [
        # "Green",
        # "Red",
        "Orange",
    ] ]
    button_at = {
        # buttons[ 0 ]: locations[ 3 ],
        # buttons[ 1 ]: locations[ 1 ],
        buttons[ 0 ]: locations[ 5 ],
    }
    is_gated = { k: False for k in connections }
    gated_connections = [
        # (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
        # (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
        (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
    ]
    for connection in gated_connections:
        is_gated[ connection ] = True

    patient_stabilization_limit = {
        # patients[ 0 ]: 20,
        patients[ 0 ]: 17,
        # patients[ 2 ]: 12,
    }
    opened_by = dict()
    # opens = { k: [ ] for k in buttons }
    for i in range( len( gated_connections ) ):
        connection = gated_connections[ i ]
        button = buttons[ i // 2 ]
        opened_by[ connection ] = button

    open_time = {
        # buttons[ 0 ]: 11,
        # buttons[ 1 ]: 11,
        buttons[ 0 ]: 8,
    }

    patient_at = {
        # patients[ 0 ]: locations[ 0 ],
        patients[ 0 ]: locations[ 4 ],
        # patients[ 2 ]: locations[ 8 ],
    }
    rigid_relations = ButtonMazeRigidRelations(
            button_at, connections, is_gated,
            patient_stabilization_limit, opened_by, open_time, patient_at, )

    stn: TemporalNetwork = TemporalNetwork(
            t_min=0,
            t_max=max( patient_stabilization_limit.values() ) + max( open_time.values() ),
    )

    t_s, t_e = stn.get_n_new_time_point_labels( 2 )
    stn.add_temporal_constraints_from(
            [
                (t_e, "<=", t_s, stn.t_max - stn.t_min),
                (t_e, ">", t_s, 0),
            ],
    )

    goal_lst: List[ TemporalGoal | MoveCall | StabilizeCall | PressButtonCall ] = [
        (t_e, "is_organized", True),
    ]
    changes: Dict[ str, List[ ObjectVarChange ] ] = {
        "at":           [ (t_s, "at", start_loc, True) ],
        "is_open":      [ ],
        "is_stable":    [ ],
        "is_organized": [ ],
    }
    t_ordered: List[ int ] = [ t_s, ]
    t_unordered: List[ int ] = [ t_e, ]
    persistences: Dict[ str, List[ ObjectVarPersistence ] ] = {
        "at":           [ ],
        "is_open":      [ ],
        "is_stable":    [ ],
        "is_organized": [ ],
    }

    domain_objects: Dict[ str, Collection ] = {
        "locations":   locations,
        "connections": connections,
        "patients":    patients,
        "buttons":     buttons,
    }
    reference_chronicle, value_chronicle = make_button_maze_chronicle_pair(
            t_ordered,
            t_unordered,
            changes,
            persistences,
            stn,
            domain_objects,
            rigid_relations,
    )
    planner = IPyHOP( temporal_methods_instance, temporal_actions_instance, verbose=3 )
    sol_plan = planner.plan(
            reference_chronicle, goal_lst, methods=temporal_methods_instance,
            actions=temporal_actions_instance,
            value_chronicle=value_chronicle,
    )
    assert_valid_plan(
            planner, sol_plan, reference_chronicle, value_chronicle, goal_lst, reference_chronicle.t_ordered[ -1 ],
    )


# multiple patient with button
def test_button_two_patient():
    patients = [ Patient( x ) for x in [
        "Blue",
        "Purple",
        # "Pink"
    ] ]
    locations = [ Location( x ) for x in range( 9 ) ]
    start_loc = locations[ 6 ]
    connections = OrderedSet(
            [
                (locations[ 0 ], locations[ 1 ]), (locations[ 1 ], locations[ 0 ]),
                (locations[ 0 ], locations[ 3 ]), (locations[ 3 ], locations[ 0 ]),
                (locations[ 1 ], locations[ 2 ]), (locations[ 2 ], locations[ 1 ]),
                (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
                (locations[ 2 ], locations[ 5 ]), (locations[ 5 ], locations[ 2 ]),
                (locations[ 3 ], locations[ 6 ]), (locations[ 6 ], locations[ 3 ]),
                # (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
                (locations[ 5 ], locations[ 8 ]), (locations[ 8 ], locations[ 5 ]),
                # (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
            ],
    )
    buttons = [ Button( x ) for x in [
        # "Green",
        # "Red",
        "Orange",
    ] ]
    button_at = {
        # buttons[ 0 ]: locations[ 3 ],
        # buttons[ 1 ]: locations[ 1 ],
        buttons[ 0 ]: locations[ 5 ],
    }
    is_gated = { k: False for k in connections }
    gated_connections = [
        # (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
        # (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
        (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
    ]
    for connection in gated_connections:
        is_gated[ connection ] = True

    patient_stabilization_limit = {
        patients[ 0 ]: 20,
        patients[ 1 ]: 17,
        # patients[ 2 ]: 12,
    }
    opened_by = dict()
    # opens = { k: [ ] for k in buttons }
    for i in range( len( gated_connections ) ):
        connection = gated_connections[ i ]
        button = buttons[ i // 2 ]
        opened_by[ connection ] = button

    open_time = {
        # buttons[ 0 ]: 11,
        # buttons[ 1 ]: 11,
        buttons[ 0 ]: 8,
    }

    patient_at = {
        patients[ 0 ]: locations[ 0 ],
        patients[ 1 ]: locations[ 4 ],
        # patients[ 2 ]: locations[ 8 ],
    }
    rigid_relations = ButtonMazeRigidRelations(
            button_at, connections, is_gated,
            patient_stabilization_limit, opened_by, open_time, patient_at, )

    stn: TemporalNetwork = TemporalNetwork(
            t_min=0,
            t_max=max( patient_stabilization_limit.values() ) + max( open_time.values() ),
    )

    t_s, t_e = stn.get_n_new_time_point_labels( 2 )
    stn.add_temporal_constraints_from(
            [
                (t_e, "<=", t_s, stn.t_max - stn.t_min),
                (t_e, ">", t_s, 0),
            ],
    )

    goal_lst: List[ TemporalGoal | MoveCall | StabilizeCall | PressButtonCall ] = [
        (t_e, "is_organized", True),
    ]
    changes: Dict[ str, List[ ObjectVarChange ] ] = {
        "at":           [ (t_s, "at", start_loc, True) ],
        "is_open":      [ ],
        "is_stable":    [ ],
        "is_organized": [ ],
    }
    t_ordered: List[ int ] = [ t_s, ]
    t_unordered: List[ int ] = [ t_e, ]
    persistences: Dict[ str, List[ ObjectVarPersistence ] ] = {
        "at":           [ ],
        "is_open":      [ ],
        "is_stable":    [ ],
        "is_organized": [ ],
    }

    domain_objects: Dict[ str, Collection ] = {
        "locations":   locations,
        "connections": connections,
        "patients":    patients,
        "buttons":     buttons,
    }
    reference_chronicle, value_chronicle = make_button_maze_chronicle_pair(
            t_ordered,
            t_unordered,
            changes,
            persistences,
            stn,
            domain_objects,
            rigid_relations,
    )
    planner = IPyHOP( temporal_methods_instance, temporal_actions_instance, verbose=3 )
    sol_plan = planner.plan(
            reference_chronicle, goal_lst, methods=temporal_methods_instance,
            actions=temporal_actions_instance,
            value_chronicle=value_chronicle,
    )
    assert_valid_plan(
            planner, sol_plan, reference_chronicle, value_chronicle, goal_lst, reference_chronicle.t_ordered[ -1 ],
    )


# multiple patient with 2 buttons
def test_2_buttons_2_patients():
    patients = [ Patient( x ) for x in [
        # "Blue",
        "Purple",
        "Pink",
    ] ]
    locations = [ Location( x ) for x in range( 9 ) ]
    start_loc = locations[ 6 ]
    connections = OrderedSet(
            [
                (locations[ 0 ], locations[ 1 ]), (locations[ 1 ], locations[ 0 ]),
                (locations[ 0 ], locations[ 3 ]), (locations[ 3 ], locations[ 0 ]),
                (locations[ 1 ], locations[ 2 ]), (locations[ 2 ], locations[ 1 ]),
                # (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
                (locations[ 2 ], locations[ 5 ]), (locations[ 5 ], locations[ 2 ]),
                (locations[ 3 ], locations[ 6 ]), (locations[ 6 ], locations[ 3 ]),
                (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
                (locations[ 5 ], locations[ 8 ]), (locations[ 8 ], locations[ 5 ]),
                (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
            ],
    )
    buttons = [ Button( x ) for x in [
        "Green",
        "Red",
        # "Orange",
    ] ]
    button_at = {
        buttons[ 0 ]: locations[ 3 ],
        buttons[ 1 ]: locations[ 1 ],
        # buttons[ 2 ]: locations[ 5 ],
    }
    is_gated = { k: False for k in connections }
    gated_connections = [
        (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
        (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
        # (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
    ]
    for connection in gated_connections:
        is_gated[ connection ] = True

    patient_stabilization_limit = {
        # patients[ 0 ]: 20,
        patients[ 0 ]: 17,
        patients[ 1 ]: 12,
    }
    opened_by = dict()
    # opens = { k: [ ] for k in buttons }
    for i in range( len( gated_connections ) ):
        connection = gated_connections[ i ]
        button = buttons[ i // 2 ]
        opened_by[ connection ] = button

    open_time = {
        buttons[ 0 ]: 11,
        buttons[ 1 ]: 11,
        # buttons[ 2 ]: 8,
    }

    patient_at = {
        # patients[ 0 ]: locations[ 0 ],
        patients[ 0 ]: locations[ 4 ],
        patients[ 1 ]: locations[ 8 ],
    }
    rigid_relations = ButtonMazeRigidRelations(
            button_at, connections, is_gated,
            patient_stabilization_limit, opened_by, open_time, patient_at, )

    stn: TemporalNetwork = TemporalNetwork(
            t_min=0,
            t_max=max( patient_stabilization_limit.values() ) + max( open_time.values() ),
    )

    t_s, t_e = stn.get_n_new_time_point_labels( 2 )
    stn.add_temporal_constraints_from(
            [
                (t_e, "<=", t_s, stn.t_max - stn.t_min),
                (t_e, ">", t_s, 0),
            ],
    )

    goal_lst: List[ TemporalGoal | MoveCall | StabilizeCall | PressButtonCall ] = [
        (t_e, "is_organized", True),
    ]
    changes: Dict[ str, List[ ObjectVarChange ] ] = {
        "at":           [ (t_s, "at", start_loc, True) ],
        "is_open":      [ ],
        "is_stable":    [ ],
        "is_organized": [ ],
    }
    t_ordered: List[ int ] = [ t_s, ]
    t_unordered: List[ int ] = [ t_e, ]
    persistences: Dict[ str, List[ ObjectVarPersistence ] ] = {
        "at":           [ ],
        "is_open":      [ ],
        "is_stable":    [ ],
        "is_organized": [ ],
    }

    domain_objects: Dict[ str, Collection ] = {
        "locations":   locations,
        "connections": connections,
        "patients":    patients,
        "buttons":     buttons,
    }
    reference_chronicle, value_chronicle = make_button_maze_chronicle_pair(
            t_ordered,
            t_unordered,
            changes,
            persistences,
            stn,
            domain_objects,
            rigid_relations,
    )
    planner = IPyHOP( temporal_methods_instance, temporal_actions_instance, verbose=3 )
    sol_plan = planner.plan(
            reference_chronicle, goal_lst, methods=temporal_methods_instance,
            actions=temporal_actions_instance,
            value_chronicle=value_chronicle,
    )
    assert_valid_plan(
            planner, sol_plan, reference_chronicle, value_chronicle, goal_lst, reference_chronicle.t_ordered[ -1 ],
    )


# test full set up
def test_all_buttons_all_patients():
    patients = [ Patient( x ) for x in [
        "Blue",
        "Purple",
        "Pink",
    ] ]
    locations = [ Location( x ) for x in range( 9 ) ]
    start_loc = locations[ 6 ]
    connections = OrderedSet(
            [
                (locations[ 0 ], locations[ 1 ]), (locations[ 1 ], locations[ 0 ]),
                (locations[ 0 ], locations[ 3 ]), (locations[ 3 ], locations[ 0 ]),
                (locations[ 1 ], locations[ 2 ]), (locations[ 2 ], locations[ 1 ]),
                (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
                (locations[ 2 ], locations[ 5 ]), (locations[ 5 ], locations[ 2 ]),
                (locations[ 3 ], locations[ 6 ]), (locations[ 6 ], locations[ 3 ]),
                (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
                (locations[ 5 ], locations[ 8 ]), (locations[ 8 ], locations[ 5 ]),
                (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
            ],
    )
    buttons = [ Button( x ) for x in [
        "Green",
        "Red",
        "Orange",
    ] ]
    button_at = {
        buttons[ 0 ]: locations[ 3 ],
        buttons[ 1 ]: locations[ 1 ],
        buttons[ 2 ]: locations[ 5 ],
    }
    is_gated = { k: False for k in connections }
    gated_connections = [
        (locations[ 4 ], locations[ 7 ]), (locations[ 7 ], locations[ 4 ]),
        (locations[ 7 ], locations[ 8 ]), (locations[ 8 ], locations[ 7 ]),
        (locations[ 1 ], locations[ 4 ]), (locations[ 4 ], locations[ 1 ]),
    ]
    for connection in gated_connections:
        is_gated[ connection ] = True

    patient_stabilization_limit = {
        patients[ 0 ]: 20,
        patients[ 1 ]: 12,
        patients[ 2 ]: 12,
    }
    opened_by = dict()
    # opens = { k: [ ] for k in buttons }
    for i in range( len( gated_connections ) ):
        connection = gated_connections[ i ]
        button = buttons[ i // 2 ]
        opened_by[ connection ] = button

    open_time = {
        buttons[ 0 ]: 11,
        buttons[ 1 ]: 11,
        buttons[ 2 ]: 8,
    }

    patient_at = {
        patients[ 0 ]: locations[ 0 ],
        patients[ 1 ]: locations[ 4 ],
        patients[ 2 ]: locations[ 8 ],
    }
    rigid_relations = ButtonMazeRigidRelations(
            button_at, connections, is_gated,
            patient_stabilization_limit, opened_by, open_time, patient_at, )

    stn: TemporalNetwork = TemporalNetwork(
            t_min=0,
            t_max=max( patient_stabilization_limit.values() ) + max( open_time.values() ),
    )

    t_s, t_e = stn.get_n_new_time_point_labels( 2 )
    stn.add_temporal_constraints_from(
            [
                (t_e, "<=", t_s, stn.t_max - stn.t_min),
                (t_e, ">", t_s, 0),
            ],
    )

    goal_lst: List[ TemporalGoal | MoveCall | StabilizeCall | PressButtonCall ] = [
        (t_e, "is_organized", True),
    ]
    changes: Dict[ str, List[ ObjectVarChange ] ] = {
        "at":           [ (t_s, "at", start_loc, True) ],
        "is_open":      [ ],
        "is_stable":    [ ],
        "is_organized": [ ],
    }
    t_ordered: List[ int ] = [ t_s, ]
    t_unordered: List[ int ] = [ t_e, ]
    persistences: Dict[ str, List[ ObjectVarPersistence ] ] = {
        "at":           [ ],
        "is_open":      [ ],
        "is_stable":    [ ],
        "is_organized": [ ],
    }

    domain_objects: Dict[ str, Collection ] = {
        "locations":   locations,
        "connections": connections,
        "patients":    patients,
        "buttons":     buttons,
    }
    reference_chronicle, value_chronicle = make_button_maze_chronicle_pair(
            t_ordered,
            t_unordered,
            changes,
            persistences,
            stn,
            domain_objects,
            rigid_relations,
    )
    planner = IPyHOP( temporal_methods_instance, temporal_actions_instance, verbose=3 )
    sol_plan = planner.plan(
            reference_chronicle, goal_lst, methods=temporal_methods_instance,
            actions=temporal_actions_instance,
            value_chronicle=value_chronicle,
    )
    print( sol_plan )
    assert_valid_plan(
            planner, sol_plan, reference_chronicle, value_chronicle, goal_lst, reference_chronicle.t_ordered[ -1 ],
    )

"""
Author(s): Paul Zaidins
Repository: https://github.com/pzaidins2/IPyHOPPER.git
Organization: University of Maryland at College Park
"""
