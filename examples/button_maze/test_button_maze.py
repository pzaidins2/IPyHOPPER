#!/usr/bin/env python
"""
File Description: unit testing for temporal blocks world domain
"""
from typing import Collection, Dict, List, Tuple

from ordered_set import OrderedSet

from examples.button_maze.button_maze_actions import Button, ButtonMazeReferenceChronicle, ButtonMazeRigidRelations, \
    ButtonMazeValueChronicle, Location, MoveCall, Patient, PressButtonCall, StabilizeCall, temporal_actions_instance
from examples.button_maze.button_maze_methods import temporal_methods_instance
from ipyhop import (ChronicleInterface, IPyHOP, ObjectVarChange, ObjectVarPersistence, TemporalGoal, TemporalNetwork)

CI = ChronicleInterface()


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
    for name, (start, end), *args in sorted( (x for x in sol_plan if x[ 0 ] != "press_button"), key=lambda x: x[ 1 ] ):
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


# plans a trip from location 0 to goal_loc in a maze with one button, at location 0
# parameters:
#   connections: one-way connections of the maze
#   gates: connections that are gated, the button opens all of them
#   goal_loc: location to reach
#   open_time: how long the gates stay open, in time units
#   deadline: latest time to reach goal_loc
#   has_plan: whether there should be a plan
# returns: tuple of the planner after planning and its value chronicle, raises AssertionError if the plan is not
# valid or
#   if there is a plan although there should be none
# assumptions: none
# limitations: no patients
def plan_trip(
        connections: List, gates: List, goal_loc: int, open_time: int = 10, deadline: int = 5, has_plan: bool = True,
) -> Tuple[ IPyHOP, ButtonMazeValueChronicle ]:
    locations = sorted( { x for connection in connections for x in connection } )
    rigid_relations = ButtonMazeRigidRelations(
            { "Red": 0 }, OrderedSet( connections ), { x: x in gates for x in connections }, { },
            { x: "Red" for x in gates }, { "Red": open_time }, { },
    )
    stn: TemporalNetwork = TemporalNetwork( 0, 40 )
    t_s, t_e = stn.get_n_new_time_point_labels( 2 )
    stn.add_temporal_constraints_from( [ (t_e, ">", t_s, 0), (t_e, "<=", t_s, deadline) ] )
    reference_chronicle, value_chronicle = make_button_maze_chronicle_pair(
            [ t_s ], [ t_e ],
            {
                "at": [ (t_s, "at", x, x == 0) for x in locations ],
                "is_open": [ (t_s, "is_open", x, False) for x in gates ],
                "is_stable": [ ],
            },
            { "at": [ ], "is_open": [ ], "is_stable": [ ] },
            stn, { "locations": locations, "connections": connections, "patients": [ ], "buttons": [ "Red" ] },
            rigid_relations,
    )
    planner = IPyHOP( temporal_methods_instance, temporal_actions_instance )
    goal_lst: List[ TemporalGoal ] = [ (t_e, "at", goal_loc, True) ]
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


# checks that the planner's data still fits together after the once-only part of plan_repair
# parameters:
#   planner: planner after plan_repair
#   value_chronicle: its value chronicle
#   current_time: time that was given to plan_repair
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
    assert planner.plan_repair( 4, [ ("is_open", gate_a, False) ] ) == {
        press_id, next( planner.sol_tree.predecessors( press_id ) )
    }
    assert_repair_consistent( planner, value_chronicle, 4 )
    time_of = planner.schedule_dict
    assert old_changes <= about_gate_b( planner.change_node_ids, value_chronicle.changes, { 0 } )
    assert old_persistences <= about_gate_b( planner.persistence_node_ids, value_chronicle.persistences, { 0 } )
    # gate a opened at 1, was seen closed at 4 and does not close again
    assert { (time_of[ x[ 0 ] ], x[ -1 ]) for x in value_chronicle.changes[ "is_open" ] if gate_a in x } == {
        (0, False), (1, True), (4, False)
    }
    assert max( time_of[ x[ 1 ] ] for x in value_chronicle.persistences[ "is_open" ] if gate_a in x and x[ -1 ] ) == 3


# after a gate is seen closed too early, its button can be pressed again
# parameters: none
# returns: None
# assumptions: none
# limitations: calls press_button directly, since plan_repair does not replan yet
def test_plan_repair_press_again():
    gate = (0, 1)
    planner, value_chronicle = plan_trip( [ gate, (1, 0) ], [ gate ], 1 )
    planner.plan_repair( 4, [ ("is_open", gate, False), ("at", 0, True), ("at", 1, False) ] )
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
    contradicted_ids = planner.plan_repair( 1, [ ("is_open", gate, False) ] )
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
        (time_of[ x[ 0 ] ], x[ 2 ]): i == 0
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
    broken_ids = planner.plan_repair( current_time, observation_lst )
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
    contradicted_ids = planner.plan_repair( 2, [ ("at", 0, True), ("at", 1, False) ] )
    assert_repair_consistent( planner, value_chronicle, 2 )
    assert goal_id in contradicted_ids
    # the move has started and did not arrive
    assert { nodes[ x ][ "info" ][ 2: ] for x in contradicted_ids if nodes[ x ][ "type" ] == "A" } == { gate }
    # nothing says anymore that the agent arrived
    assert { (time_of[ x[ 0 ] ], x[ -1 ]) for x in value_chronicle.changes[ "at" ] if x[ 2 ] == 1 } == {
        (0, False), (2, False)
    }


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
    assert sol_plan == [
        ('move', (0, 1), 6, 3),
        ('move', (1, 2), 3, 0),
        ('move', (2, 3), 0, 1),
        ('move', (3, 4), 1, 2),
        ('move', (4, 5), 2, 5),
        ('move', (5, 6), 5, 8),
        ('stabilize', (6, 7), 'Pink'),
        ('move', (7, 8), 8, 7),
        ('move', (8, 9), 7, 4),
        ('stabilize', (9, 10), 'Purple'),
        ('move', (10, 11), 4, 1),
        ('move', (11, 12), 1, 0),
        ('stabilize', (12, 13), 'Blue'),
    ]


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
    assert sol_plan == [
        ('move', (0, 1), 6, 3), ('move', (1, 2), 3, 0), ('move', (2, 3), 0, 1), ('move', (3, 4), 1, 2),
        ('move', (4, 5), 2, 5), ('press_button', (5, 6, 14, 15), 'Orange'), ('move', (6, 7), 5, 2),
        ('move', (7, 8), 2, 1), ('move', (8, 9), 1, 4), ('stabilize', (9, 10), 'Purple'),
    ]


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
    assert sol_plan == [
        ('move', (0, 1), 6, 3), ('move', (1, 2), 3, 0), ('move', (2, 3), 0, 1), ('move', (3, 4), 1, 2),
        ('move', (4, 5), 2, 5), ('press_button', (5, 6, 14, 15), 'Orange'), ('move', (6, 7), 5, 2),
        ('move', (7, 8), 2, 1), ('move', (8, 9), 1, 4), ('stabilize', (9, 10), 'Purple'), ('move', (14, 15), 4, 1),
        ('move', (15, 16), 1, 0), ('stabilize', (16, 17), 'Blue'),
    ]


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
    assert sol_plan == [
        ('move', (0, 1), 6, 3), ('move', (1, 2), 3, 0), ('move', (2, 3), 0, 1), ('move', (3, 4), 1, 0),
        ('press_button', (3, 4, 15, 16), 'Red'), ('move', (4, 5), 0, 3), ('press_button', (5, 6, 17, 18), 'Green'),
        ('move', (6, 7), 3, 0), ('move', (7, 8), 0, 1), ('move', (8, 9), 1, 2), ('move', (9, 10), 2, 5),
        ('move', (10, 11), 5, 8), ('stabilize', (11, 12), 'Pink'), ('move', (12, 13), 8, 7), ('move', (13, 14), 7, 4),
        ('stabilize', (14, 15), 'Purple'),
    ]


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
