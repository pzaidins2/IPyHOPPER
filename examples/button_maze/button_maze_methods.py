#!/usr/bin/env python
"""
File Description: methods for temporal variant of blocksworld domain. Actions have duration and may be concurrent
"""
from collections import deque
from itertools import permutations
from typing import Deque, Dict, FrozenSet, Iterator, List, Optional, Tuple

import networkx as nx

from examples.button_maze.button_maze_actions import (Button, ButtonMazeReferenceChronicle, ButtonMazeValueChronicle,
    Connection, FinishOrganizeCall, Location, MoveCall, Patient, PressButtonCall, StabilizeCall)
from ipyhop import (ChronicleInterface, ObjectVarChange, ObjectVarPersistence, RestorationTuple,
    TemporalConstraint, TemporalMethodOutput, TemporalMethods,
    TemporalNetwork, TemporalRestorationTuple)

# Potential additions
# use shortest paths to lowerbound travel time - prune dead ends as early as possible
#

CI = ChronicleInterface()
temporal_methods_instance = TemporalMethods()

AtGoal = Tuple[ int, str, Location, bool ]
StabilizeGoal = Tuple[ int, str, Patient, bool ]
OrganizedGoal = Tuple[ int, str, bool ]


# helper functions for finding valid paths between two points in button maze
def path_planning_helper(start_loc, end_loc, ):
    pass


# # a single open connection exists between current location and goal location at t_now
# def tgm_navigate_single_move(
#         reference_chronicle: ButtonMazeReferenceChronicle, value_chronicle: ButtonMazeValueChronicle,
#         temporal_goal: AtGoal,
# ) -> Iterator[ TemporalMethodOutput ]:
#     # localize variables
#     t_e: int = temporal_goal[ 0 ]
#     predicate: str = temporal_goal[ 1 ]
#     goal_loc: Location = temporal_goal[ 2 ]
#     bool_val: bool = temporal_goal[ -1 ]
#     temporal_network: TemporalNetwork = value_chronicle.temporal_network
#     locations = value_chronicle.domain_objects[ "locations" ]
#     connections = value_chronicle.domain_objects[ "connections" ]
#     is_gated = value_chronicle.rigid_relations.is_gated
#     assert predicate == "at" and bool_val == True
#     # object constraints
#     t_now = reference_chronicle.t_ordered[ -1 ]
#     if t_now == t_e:
#         return
#         # t_0 = min_stn.get_n_new_time_point_labels( 1 )[ 0 ]
#     # must currently be a single open connection away from the goal
#     for start_loc in locations:
#         connection: Connection = (start_loc, goal_loc)
#         if connection in connections:
#             # connection is either open or ungated
#             if not is_gated[ connection ] or CI.verify_object_assertion_list(
#                     reference_chronicle,
#                     value_chronicle,
#                     [
#                         (t_now, "at", start_loc, True),
#                         (t_now, "is_open", connection, True),
#                     ],
#             ):
#                 # temporal constraints
#                 temporal_constraint_lst: List[ TemporalConstraint ] = [
#                     (t_e, "==", t_now, 1),
#                 ]
#                 # change assertions
#                 change_assertion_lst: List[ ObjectVarChange ] = [ ]
#                 # persistence assertions
#                 persistence_assertion_lst: List[ ObjectVarPersistence ] = [
#                     (t_now, t_now, "at", start_loc, True),
#                     *[ (t_now, t_now, "at", x, False) for x in filter( lambda x: x != start_loc, locations ) ],
#                 ]
#                 # initialize rollback data structures
#                 temporal_restoration_tup: TemporalRestorationTuple = ([ ], [ ], [ ])
#                 change_update_dict = { }
#                 persistence_update_dict = { }
#                 new_reference_chronicle = reference_chronicle.copy()
#                 if CI.update_chronicle(
#                         new_reference_chronicle, value_chronicle, change_assertion_lst, persistence_assertion_lst,
#                         temporal_constraint_lst, temporal_restoration_tup=temporal_restoration_tup,
#                         change_update_dict=change_update_dict, persistence_update_dict=persistence_update_dict,
#                 ):
#                     # define list of subgoals
#
#                     subgoal_lst: List[ MoveCall ] = [ ("move", (t_now, t_e), start_loc, goal_loc) ]
#                     restoration_tup: RestorationTuple = (new_reference_chronicle, temporal_restoration_tup)
#                     method_output: TemporalMethodOutput = (restoration_tup, subgoal_lst)  # type: ignore
#                     yield method_output
#                     # break

# identify all patients that are unstable, make appropriate goals, constrain and order is_stable goals
# ends with the closing action finish_organize, which starts once all of them are stable and makes the goal true
# parameters:
#   reference_chronicle: how much of value_chronicle is currently in effect
#   value_chronicle: facts, temporal network and maze layout, updated while a yielded option is in use
#   temporal_goal: (time point label, "is_organized", True)
# returns: iterator of options, one for each order of the patients that is possible, each a tuple of what is needed to
#   undo it and its subgoals
# assumptions: the goal leaves one time unit for the closing action after the last patient is stable, see the domain
#   description in button_maze_actions.py
# limitations: none
def tgm_organize_stabilization_goals(
        reference_chronicle: ButtonMazeReferenceChronicle, value_chronicle: ButtonMazeValueChronicle,
        temporal_goal: OrganizedGoal,
) -> Iterator[ TemporalMethodOutput ]:
    t_start: int = reference_chronicle.t_ordered[ 0 ]
    t_now: int = reference_chronicle.t_ordered[ -1 ]
    t_end: int = temporal_goal[ 0 ]
    patient_stabilization_limit = value_chronicle.rigid_relations.patient_stabilization_limit
    # identify patients that need help now, in a repair some may have become stable since the start
    patient_lst: List[ Patient ] = [ *value_chronicle.domain_objects[ "patients" ] ]
    unstable_patient_lst: List[ Patient ] = [ ]
    for i in range( len( patient_lst ) ):
        patient: Patient = patient_lst[ i ]
        if CI.verify_object_assertion_list(
                reference_chronicle,
                value_chronicle,
                [ (t_now, "is_stable", patient, False), ],
        ):
            unstable_patient_lst.append( patient )
    # make an is_stable goal for each patient in need
    is_stable_time_point_lst = CI.get_n_new_time_point_labels( value_chronicle, len( unstable_patient_lst ) )
    subgoal_lst: List[ StabilizeGoal ] = [
        (tp, "is_stable", patient, True) for patient, tp in zip( unstable_patient_lst, is_stable_time_point_lst )
    ]
    # start of the closing action
    t_finish: int = CI.get_n_new_time_point_labels( value_chronicle, 1 )[ 0 ]
    finish_call: FinishOrganizeCall = ("finish_organize", (t_finish, t_end))
    # patients remain stable after being stabilized
    persistence_assertion_lst: List[ ObjectVarPersistence ] = [
        (tp, t_end, "is_stable", patient, True) for patient, tp in zip( unstable_patient_lst, is_stable_time_point_lst )
    ]
    # constrain patient is_stable goals to meet deadline for each patient
    proto_temporal_constraint_lst: List[ TemporalConstraint ] = [
        (tp, "<=", t_start, patient_stabilization_limit[ patient ]) for patient, tp in
        zip( unstable_patient_lst, is_stable_time_point_lst )
    ]
    # they are not stable now, so they can only be stable later
    # without this, an explicit "not stable now" could conflict with them staying stable, and every order is rejected
    proto_temporal_constraint_lst += [ (tp, ">", t_now, 0) for tp in is_stable_time_point_lst ]

    # attempt all possible ordering of patients
    permuted_ordering = [ *permutations( range( len( unstable_patient_lst ) ) ) ]
    permuted_ordering.sort(
            key=lambda x: sum(
                    [ patient_stabilization_limit[ unstable_patient_lst[ x[ i ] ] ] > patient_stabilization_limit[
                        unstable_patient_lst[ x[ i + 1 ] ] ] for i in
                        range( len( x ) - 1 ) ],
            ),
    )
    for ordering in permuted_ordering:
        temporal_constraint_lst: List[ TemporalConstraint ] = [
            *proto_temporal_constraint_lst, (t_end, "==", t_finish, 1),
        ]
        # order the patient time points
        for i in range( len( ordering ) ):
            index_0: int = ordering[ i ]
            tp_0: int = is_stable_time_point_lst[ index_0 ]
            if i < len( ordering ) - 1:
                index_1: int = ordering[ i + 1 ]
                tp_1: int = is_stable_time_point_lst[ index_1 ]
                temporal_constraint_lst.append(
                        (tp_0, "<", tp_1, 0),
                )
            else:
                temporal_constraint_lst.append(
                        (tp_0, "<=", t_finish, 0),
                )

        # change assertions
        change_assertion_lst: List[ ObjectVarChange ] = [ ]

        # initialize rollback data structures
        temporal_restoration_tup: TemporalRestorationTuple = ([ ], [ ], [ ])
        change_update_dict = { }
        persistence_update_dict = { }
        new_reference_chronicle = reference_chronicle.copy()
        if CI.update_chronicle(
                new_reference_chronicle, value_chronicle, change_assertion_lst, persistence_assertion_lst,
                temporal_constraint_lst, temporal_restoration_tup=temporal_restoration_tup,
                change_update_dict=change_update_dict, persistence_update_dict=persistence_update_dict,
        ):
            restoration_tup: RestorationTuple = (new_reference_chronicle, temporal_restoration_tup)
            # a new list for every order, because the planner adds time points to it
            method_output: TemporalMethodOutput = (restoration_tup, [ *subgoal_lst, finish_call ])  # type: ignore
            yield method_output
            # break


# travel times from loc using only connections that can be passed
# a connection can be passed if it is ungated, in open_gates, or opened by a button in pressed
# parameters:
#   rigid_relations: maze layout, which connections are gated and which button opens each gate
#   loc: location to travel from
#   open_gates: gated connections to treat as open
#   pressed: buttons whose gates are to be treated as open
# returns: travel time in time units for every location that can be reached, others are left out
# assumptions: each move takes one time unit
#              every gated connection not in open_gates has a button in rigid_relations.opened_by
# limitations: ignores when gates open and close, every passable gate counts as open the whole time
def passable_travel_times(rigid_relations, loc: Location, open_gates, pressed) -> Dict[ Location, int ]:
    passable = nx.DiGraph()
    passable.add_node( loc )
    passable.add_edges_from(
            (
                x for x in rigid_relations.connection_graph.edges
                if not rigid_relations.is_gated[ x ] or x in open_gates or rigid_relations.opened_by[ x ] in pressed
            ),
    )
    return nx.single_source_shortest_path_length( passable, loc )


# whether every patient still waiting could be stabilized in time if the agent were at loc, elapsed time units from now
# relaxed problem: a gate stays open once its button is pressed, so False means there is no way to meet every deadline
# with the button presses that are placed so far and those the agent can still make after it has arrived at loc
# a press that could start now, before the agent leaves, but is not placed yet is not counted
# refusing the move is fine then, because the planner also tries to place that press first, and then it is counted
# parameters:
#   reference_chronicle: how much of value_chronicle is currently in effect
#   value_chronicle: facts, temporal network and maze layout, not changed
#   loc: location the agent would be at
#   elapsed: time units from now until the agent is at loc
# returns: False if some patient cannot be stabilized in time, True if there may be a way
# assumptions: every waiting patient has a persistence that they are stable, starting when they have to be stable
#   moving and stabilizing take one time unit each
#   the planner tries every order of placing presses and moves, otherwise a plan could be lost
# limitations: True does not mean that there is a way, because gates close again
def can_meet_deadlines(
        reference_chronicle: ButtonMazeReferenceChronicle, value_chronicle: ButtonMazeValueChronicle,
        loc: Location, elapsed: int,
) -> bool:
    rigid_relations = value_chronicle.rigid_relations
    temporal_network: TemporalNetwork = value_chronicle.temporal_network
    t_now: int = reference_chronicle.t_ordered[ -1 ]
    changes = { k: v[ :reference_chronicle.changes[ k ] ] for k, v in value_chronicle.changes.items() }
    persistences = { k: v[ :reference_chronicle.persistences[ k ] ] for k, v in value_chronicle.persistences.items() }

    already_stable = { x[ 2 ] for x in changes[ "is_stable" ] if x[ -1 ] }
    # time point each waiting patient must be stable by, and the most time that could be left until then
    due: Dict[ Patient, int ] = { }
    for t_stable, _, _, patient, bool_val in persistences[ "is_stable" ]:
        if bool_val and patient not in already_stable:
            due.setdefault( patient, t_stable )
    time_left: Dict[ Patient, int ] = { }
    for patient, t_stable in due.items():
        offset_bounds = temporal_network.get_offset_bounds( t_now, t_stable )
        time_left[ patient ] = temporal_network.t_max - temporal_network.t_min if offset_bounds is None else \
            offset_bounds[ 1 ]
    maybe_open = { x[ 2 ] for x in changes[ "is_open" ] if x[ -1 ] }
    # a gate opens one time unit after its button press starts, so a gate due to open by t_now + 1 has had its button
    # pressed already, for anything later the agent still has to go to the button
    maybe_open |= {
        x[ 3 ] for x in persistences[ "is_open" ]
        if x[ -1 ] and temporal_network.is_strictly_less_than_or_equal( x[ 0 ], t_now, offset=1 )
    }

    def search(curr_loc, time, remaining, pressed) -> bool:
        if not remaining:
            return True
        # even with every gate open, no patient may be out of reach
        lower_bound = rigid_relations.shortest_path_lengths[ curr_loc ]
        if any(
                time + lower_bound.get( rigid_relations.patient_at[ x ], float( "inf" ) ) + 1 > time_left[ x ]
                for x in remaining
        ):
            return False
        distance = passable_travel_times( rigid_relations, curr_loc, maybe_open, pressed )
        for patient in remaining:
            others = remaining - { patient }
            # respect any order already imposed on the patients
            if any( temporal_network.is_strictly_less_than( due[ x ], due[ patient ] ) for x in others ):
                continue
            # stabilizing takes one time unit
            patient_loc = rigid_relations.patient_at[ patient ]
            t_done = time + distance.get( patient_loc, float( "inf" ) ) + 1
            if t_done <= time_left[ patient ] and search( patient_loc, t_done, others, pressed ):
                return True
        for button in rigid_relations.opens:
            button_loc = rigid_relations.button_at[ button ]
            if button not in pressed and button_loc in distance:
                if search( button_loc, time + distance[ button_loc ], remaining, pressed | { button } ):
                    return True
        return False

    return search( loc, elapsed, frozenset( due ), frozenset() )


# navigate recursive call no buttons
def tgm_navigate_base(
        reference_chronicle: ButtonMazeReferenceChronicle, value_chronicle: ButtonMazeValueChronicle,
        temporal_goal: AtGoal,
) -> Iterator[ TemporalMethodOutput ]:
    # localize variables
    t_e: int = temporal_goal[ 0 ]
    predicate: str = temporal_goal[ 1 ]
    goal_loc: Location = temporal_goal[ 2 ]
    bool_val: bool = temporal_goal[ -1 ]
    temporal_network: TemporalNetwork = value_chronicle.temporal_network
    locations = value_chronicle.domain_objects[ "locations" ]
    connections = value_chronicle.domain_objects[ "connections" ]
    is_gated = value_chronicle.rigid_relations.is_gated
    connection_graph: nx.Graph = value_chronicle.rigid_relations.connection_graph
    t_now = reference_chronicle.t_ordered[ -1 ]
    assert predicate == "at" and bool_val == True
    # current position
    start_loc = None
    for loc in locations:
        if CI.verify_object_assertion_list(
                reference_chronicle,
                value_chronicle,
                [
                    (t_now, "at", loc, True),
                ],
        ):
            start_loc: Location = loc
            break
    if start_loc == goal_loc:
        # raise ValueError("Start location is goal, but goal verification failed")
        print( "Start location is goal, but goal verification failed" )
        print( t_now )
        print( temporal_goal )
        print( value_chronicle.changes[ "at" ][ :reference_chronicle.changes[ "at" ] ] )
        return
    if start_loc is None:
        # raise ValueError("Start location cannot be determined")
        print( "Start location cannot be determined" )
        print( t_now )
        print( temporal_goal )
        print( value_chronicle.changes[ "at" ][ :reference_chronicle.changes[ "at" ] ] )
        return
    print( "BASE NAVIGATE" )
    print( temporal_goal )
    print( start_loc )
    # maximum time allowed for travel
    # print( "TIME OFFSET CHECK" )
    # print( t_now, t_e )
    # print( [ *temporal_network.min_stn.edges.data() ] )

    offset_bounds: Optional[ Tuple[ int, int ] ] = temporal_network.get_offset_bounds( t_now, t_e )
    if offset_bounds is None:
        delta_t_max: int = abs( temporal_network.t_max - temporal_network.t_min )
    else:
        delta_t_max: int = offset_bounds[ 1 ]
    print( "DELTA T MAX" )
    print( delta_t_max )
    # consider all simple paths between start_loc and goal_loc short enough to allow for travel
    path_gen: Iterator[ List[ Location ] ] = nx.all_simple_paths( connection_graph, start_loc, goal_loc, delta_t_max )
    # sort paths shortest to longest
    path_lst: List[ List[ Location ] ] = sorted( path_gen, key=lambda x: len( x ) )
    # time point label for next move action end
    t_move_end = temporal_network.get_n_new_time_point_labels( 1 )[ 0 ]
    valid_path_lst: List[ List[ Location ] ] = [ ]
    valid_paths_temporal_constraint_lst_lst: List[ List[ TemporalConstraint ] ] = [ ]
    # consider each path
    print( "CONSIDERING PATHS:" )
    for path in path_lst:
        print( path )
        path_valid: bool = True
        # temporal constraints
        # not t_now and move duration is 1

        # ensure each edge in path would be open for passage
        for i in range( len( path ) - 1 ):
            curr_loc: Location = path[ i ]
            next_loc: Location = path[ i + 1 ]
            next_connection: Connection = (curr_loc, next_loc)
            # ungated connections are always open
            if is_gated[ next_connection ]:
                # okay if gate would be open for traversal at arrival estimate (i units in the future)
                if not CI.verify_object_assertion_list(
                        reference_chronicle,
                        value_chronicle,
                        [
                            (t_now, "is_open", next_connection, True),
                        ],
                        offset=i,
                ):
                    path_valid = False
                    print( "INVALID PATH, CONNECTION AT FAULT: " + str( next_connection ) )
                    break
        print( "PATH VALID" )
        # only paths already set as open
        if path_valid:
            # ignore paths that have the same first move
            # not doing this results in a large number of redundant calls
            if all( map( lambda x: path[ 1 ] != x[ 1 ], valid_path_lst ) ):
                valid_path_lst.append( path )
                # test if enough time
                path_temporal_constraint_lst: List[ TemporalConstraint ] = [
                    (t_e, ">=", t_now, len( path ) - 1),
                    (t_move_end, "==", t_now, 1),
                ]
                valid_paths_temporal_constraint_lst_lst.append( path_temporal_constraint_lst )
    if start_loc is not None:
        for i in range( len( valid_path_lst ) ):
            chosen_path: List[ Location ] = valid_path_lst[ i ]
            next_loc: Location = chosen_path[ 1 ]
            # don't make a move that leaves some patient impossible to stabilize in time
            if not can_meet_deadlines( reference_chronicle, value_chronicle, next_loc, 1 ):
                continue
            for use_safe in [ False ]:
                temporal_constraint_lst: List[ TemporalConstraint ] = [ *valid_paths_temporal_constraint_lst_lst[ i ] ]
                if use_safe:
                    temporal_constraint_lst += CI.get_safe_temporal_constraint_list(
                            (t_move_end, "at", next_loc, True),
                            reference_chronicle, value_chronicle,
                    )
                # change assertions
                change_assertion_lst: List[ ObjectVarChange ] = [ ]
                # persistence assertions
                # start location may be revisited, another goal can need a detour before this one is achieved
                # shortest paths are tried first, a longer one may loop back but only until the deadline as moves take time
                persistence_assertion_lst: List[ ObjectVarPersistence ] = [ ]
                # initialize rollback data structures
                temporal_restoration_tup: TemporalRestorationTuple = ([ ], [ ], [ ])
                change_update_dict = { }
                persistence_update_dict = { }
                new_reference_chronicle = reference_chronicle.copy()
                if CI.update_chronicle(
                        new_reference_chronicle, value_chronicle, change_assertion_lst, persistence_assertion_lst,
                        temporal_constraint_lst, temporal_restoration_tup=temporal_restoration_tup,
                        change_update_dict=change_update_dict, persistence_update_dict=persistence_update_dict,
                ):
                    # define list of subgoals
                    # move first step in path
                    subgoal_lst: List[ MoveCall | AtGoal ] = [
                        ("move", (t_now, t_move_end), start_loc, next_loc),
                        temporal_goal,
                    ]
                    restoration_tup: RestorationTuple = (new_reference_chronicle, temporal_restoration_tup)
                    method_output: TemporalMethodOutput = (restoration_tup, subgoal_lst)  # type: ignore
                    yield method_output
                    # break


# least travel time from start_loc to goal_loc that visits the location of every given button on the way
# any other button may be visited too, because a given button can be behind the gate of another one
# a gate can be used if it is open or planned to be open at any time, or once its button has been visited
# parameters:
#   reference_chronicle: how much of value_chronicle is currently in effect
#   value_chronicle: facts, temporal network and maze layout
#   start_loc: location of the agent now
#   goal_loc: location the agent has to end at
#   button_lst: buttons that must all be visited, in any order
# returns: travel time in time units, or None if there is no such trip
# assumptions: each move takes one time unit, pressing a button does not delay the agent
# limitations: ignores how long gates stay open, so the real trip can take longer but never less
#              looks at every set of visited buttons in the worst case, so it is slow for many buttons
def min_travel_time_via_buttons(
        reference_chronicle: ButtonMazeReferenceChronicle, value_chronicle: ButtonMazeValueChronicle,
        start_loc: Location, goal_loc: Location, button_lst: List[ Button ],
) -> Optional[ int ]:
    rigid_relations = value_chronicle.rigid_relations
    changes = value_chronicle.changes[ "is_open" ][ :reference_chronicle.changes[ "is_open" ] ]
    persistences = value_chronicle.persistences[ "is_open" ][ :reference_chronicle.persistences[ "is_open" ] ]
    maybe_open = { x[ 2 ] for x in changes if x[ -1 ] } | { x[ 3 ] for x in persistences if x[ -1 ] }

    # buttons visited after arriving at loc
    def visit(loc: Location, visited: FrozenSet[ Button ]) -> FrozenSet[ Button ]:
        return visited | { x for x, button_loc in rigid_relations.button_at.items() if button_loc == loc }

    # breadth first, so the first time a location is reached with a set of visited buttons is the earliest
    start: Tuple[ Location, FrozenSet[ Button ] ] = (start_loc, visit( start_loc, frozenset() ))
    travel_time: Dict[ Tuple[ Location, FrozenSet[ Button ] ], int ] = { start: 0 }
    queue: Deque[ Tuple[ Location, FrozenSet[ Button ] ] ] = deque( [ start ] )
    while queue:
        curr = queue.popleft()
        curr_loc, visited = curr
        if curr_loc == goal_loc and visited.issuperset( button_lst ):
            return travel_time[ curr ]
        for connection in rigid_relations.connection_graph.edges( curr_loc ):
            if (not rigid_relations.is_gated[ connection ] or connection in maybe_open or
                    rigid_relations.opened_by[ connection ] in visited):
                next_loc: Location = connection[ 1 ]
                following = (next_loc, visit( next_loc, visited ))
                if following not in travel_time:
                    travel_time[ following ] = travel_time[ curr ] + 1
                    queue.append( following )
    return None


# navigate recursive call with buttons, presses every button whose gate is closed on a path to the goal
# parameters:
#   reference_chronicle: how much of value_chronicle is currently in effect
#   value_chronicle: facts, temporal network and maze layout, updated while a yielded option is in use
#   temporal_goal: location to be at, as (time point label, "at", location, True)
# returns: iterator of options, each a tuple of what is needed to undo it and its subgoals, empty if there are none
# assumptions: each move takes one time unit, gates only have to be open at the start of a move through them
# limitations: does not check that a gate stays open long enough to get through, that is left to the moves
def tgm_navigate_with_button(
        reference_chronicle: ButtonMazeReferenceChronicle, value_chronicle: ButtonMazeValueChronicle,
        temporal_goal: AtGoal,
) -> Iterator[ TemporalMethodOutput ]:
    # localize variables
    t_e: int = temporal_goal[ 0 ]
    predicate: str = temporal_goal[ 1 ]
    goal_loc: Location = temporal_goal[ 2 ]
    bool_val: bool = temporal_goal[ -1 ]
    temporal_network: TemporalNetwork = value_chronicle.temporal_network
    locations = value_chronicle.domain_objects[ "locations" ]
    connections = value_chronicle.domain_objects[ "connections" ]
    is_gated = value_chronicle.rigid_relations.is_gated
    connection_graph: nx.Graph = value_chronicle.rigid_relations.connection_graph
    opened_by = value_chronicle.rigid_relations.opened_by
    button_at = value_chronicle.rigid_relations.button_at
    open_time = value_chronicle.rigid_relations.open_time
    t_now = reference_chronicle.t_ordered[ -1 ]
    opens = value_chronicle.rigid_relations.opens
    assert predicate == "at" and bool_val == True
    # current position
    start_loc = None
    for loc in locations:
        if CI.verify_object_assertion_list(
                reference_chronicle,
                value_chronicle,
                [
                    (t_now, "at", loc, True),
                ],
        ):
            start_loc: Location = loc
            break
    if start_loc == goal_loc:
        # raise ValueError("Start location is goal, but goal verification failed")
        print( "Start location is goal, but goal verification failed" )
        return
    if start_loc is None:
        # raise ValueError("Start location cannot be determined")
        print( "Start location cannot be determined" )
        return
    # print( "OFFSET BOUND BUTTON METHOD" )
    # print( t_now, t_e )
    # print( [ *temporal_network.min_stn.edges.data() ] )
    # maximum time allowed for travel
    offset_bounds: Optional[ Tuple[ int, int ] ] = temporal_network.get_offset_bounds( t_now, t_e )
    if offset_bounds is None:
        delta_t_max = abs( temporal_network.t_max - temporal_network.t_min )
    else:
        delta_t_max: int = offset_bounds[ 1 ]
    # consider all simple paths between start_loc and goal_loc short enough to allow for travel
    path_gen: Iterator[ List[ Location ] ] = nx.all_simple_paths( connection_graph, start_loc, goal_loc, delta_t_max )
    # sort paths shortest to longest
    path_lst: List[ List[ Location ] ] = sorted( path_gen, key=lambda x: len( x ) )
    # # time point label for next move action end
    # t_move_end = temporal_network.get_n_new_time_point_labels( 1 )[ 0 ]
    # track paths to destination from current location
    valid_path_lst: List[ List[ Location ] ] = [ ]
    # temporal constraints by path
    valid_paths_temporal_constraint_lst_lst: List[ List[ TemporalConstraint ] ] = [ ]
    # buttons needed for each path
    buttons_needed_lst_lst: List[ List[ Button ] ] = [ ]
    # time point labels
    button_start_time_points_lst_lst: List[ List[ int ] ] = [ ]
    gate_open_time_points_lst_lst: List[ List[ int ] ] = [ ]
    gate_last_open_time_points_lst_lst: List[ List[ int ] ] = [ ]
    gate_close_time_points_lst_lst: List[ List[ int ] ] = [ ]
    # how long each gate is open
    gate_open_time_offset_lst_lst: List[ List[ int ] ] = [ ]
    # persistence constraints
    persistence_assertion_lst_lst: List[ List[ ObjectVarPersistence ] ] = [ ]
    # object assertions
    change_assertions_lst_lst: List[ List[ ObjectVarChange ] ] = [ ]
    # consider each path
    for path in path_lst:
        has_gate: bool = False
        buttons_needed_lst: List[ Button ] = [ ]
        # not t_now and move duration is
        # ensure each edge in path would be open for passage
        for i in range( len( path ) - 1 ):
            curr_loc: Location = path[ i ]
            next_loc: Location = path[ i + 1 ]
            next_connection: Connection = (curr_loc, next_loc)
            # ungated connections are always open
            if is_gated[ next_connection ]:
                # okay if gate would be open for traversal at arrival estimate (i units in the future)
                if CI.verify_object_assertion_list(
                        reference_chronicle,
                        value_chronicle,
                        [
                            (t_now, "is_open", next_connection, False),
                        ],
                        offset=i,
                ):
                    has_gate = True
                    gate_button: Button = opened_by[ next_connection ]
                    buttons_needed_lst.append( gate_button )
        buttons_needed_lst = list( dict.fromkeys( buttons_needed_lst ) )

        # previous method handles cases where button presses are uneeded
        if has_gate:
            # only care about unique next location, sets of buttons needed tuples
            if all(
                    map(
                            lambda x: (path[ 0 ], set( buttons_needed_lst )) != (x[ 0 ], set( x[ 1 ] )),
                            zip( valid_path_lst, buttons_needed_lst_lst ),
                    ),
            ):
                # every button has to be pressed before arrival, don't commit to buttons there is no time to visit
                button_travel_time: Optional[ int ] = min_travel_time_via_buttons(
                        reference_chronicle, value_chronicle, start_loc, goal_loc, buttons_needed_lst,
                )
                if button_travel_time is None:
                    continue
                min_travel_time: int = max( len( path ) - 1, button_travel_time )
                if min_travel_time > delta_t_max:
                    continue
                valid_path_lst.append( path )
                buttons_needed_lst_lst.append( buttons_needed_lst )
                button_start_time_points = temporal_network.get_n_new_time_point_labels( len( buttons_needed_lst ) )
                gate_open_time_points = temporal_network.get_n_new_time_point_labels( len( buttons_needed_lst ) )
                gate_last_open_time_points = temporal_network.get_n_new_time_point_labels( len( buttons_needed_lst ) )
                gate_close_time_points = temporal_network.get_n_new_time_point_labels( len( buttons_needed_lst ) )
                gate_open_time_offsets = [ open_time[ x ] for x in buttons_needed_lst ]
                # test if enough time
                path_temporal_constraint_lst: List[ TemporalConstraint ] = [
                    # minimum time is length of path minus initial position, or longer if buttons are out of the way
                    (t_e, ">=", t_now, min_travel_time),
                    # # next move takes single time unit
                    # (t_move_end, "==", t_now, 1),
                    # button press must be between t_now (included) and t_end (excluded)
                    *[ (t_now, "<=", x, 0) for x in button_start_time_points ],
                    # gates may close before t_end, each move checks that its own gate is open when it starts
                    *[ (x, "<", t_e, 0) for x in button_start_time_points ],
                    # gate opens
                    *[ (x[ 1 ], "==", x[ 0 ], 1) for x in zip( button_start_time_points, gate_open_time_points ) ],
                    # when gate is open for
                    *[ (x[ 1 ], "==", x[ 0 ], x[ 2 ]) for x in
                        zip( gate_open_time_points, gate_last_open_time_points, gate_open_time_offsets ) ],
                    # gate closing
                    *[ (x[ 1 ], "==", x[ 0 ], 1) for x in zip( gate_last_open_time_points, gate_close_time_points ) ],
                ]
                # add persistence assertion for gate staying open
                path_persistence_assertion_lst = [ ]
                for b, s, e in zip( buttons_needed_lst, gate_open_time_points, gate_last_open_time_points ):
                    for g in opens[ b ]:
                        path_persistence_assertion_lst.append( (s, e, "is_open", g, True), )
                for b, s in zip( buttons_needed_lst, button_start_time_points ):
                    for g in opens[ b ]:
                        path_persistence_assertion_lst.append( (s, s, "is_open", g, False), )
                # set gate as open (no is_open goal, this should not cause issue
                # path_change_assertion_lst = [
                #     *[ (x[ 0 ], "is_open", x[ 2 ], True) for x in zip(
                #             gate_open_time_points, gate_last_open_time_points, button_start_time_points,
                #             buttons_needed_lst,
                #     ) ],
                # ]
                valid_paths_temporal_constraint_lst_lst.append( path_temporal_constraint_lst )
                button_start_time_points_lst_lst.append( button_start_time_points )
                gate_open_time_points_lst_lst.append( gate_open_time_points )
                gate_last_open_time_points_lst_lst.append( gate_last_open_time_points )
                gate_close_time_points_lst_lst.append( gate_close_time_points )
                gate_open_time_offset_lst_lst.append( gate_open_time_offsets )
                persistence_assertion_lst_lst.append( path_persistence_assertion_lst )
            else:
                # no buttons needed, do not use method for this path
                continue
    if start_loc is not None:
        for i in range( len( valid_path_lst ) ):
            chosen_path: List[ Location ] = valid_path_lst[ i ]
            next_loc: Location = chosen_path[ 1 ]
            buttons_needed_lst: List[ Button ] = buttons_needed_lst_lst[ i ]
            button_loc_lst: List[ Location ] = [ *map( lambda x: button_at[ x ], buttons_needed_lst ) ]
            button_start_time_points: List[ int ] = button_start_time_points_lst_lst[ i ]
            gate_open_time_points: List[ int ] = gate_open_time_points_lst_lst[ i ]
            gate_last_open_time_points: List[ int ] = gate_last_open_time_points_lst_lst[ i ]
            gate_close_time_points: List[ int ] = gate_close_time_points_lst_lst[ i ]
            for use_safe in [ False ]:
                temporal_constraint_lst: List[ TemporalConstraint ] = [ *valid_paths_temporal_constraint_lst_lst[ i ] ]
                at_button = [ (x[ 1 ], "at", x[ 0 ], True) for x in zip( button_loc_lst, button_start_time_points ) ]
                if use_safe:
                    for change in at_button:
                        temporal_constraint_lst += CI.get_safe_temporal_constraint_list(
                                change,
                                reference_chronicle,
                                value_chronicle,
                        )
                # change assertions
                change_assertion_lst: List[ ObjectVarChange ] = [ ]
                # persistence assertions
                persistence_assertion_lst: List[ ObjectVarPersistence ] = persistence_assertion_lst_lst[ i ]
                # initialize rollback data structures
                temporal_restoration_tup: TemporalRestorationTuple = ([ ], [ ], [ ])
                change_update_dict = { }
                persistence_update_dict = { }
                new_reference_chronicle = reference_chronicle.copy()
                # define list of subgoals
                # move first step in path
                subgoal_lst: List[ MoveCall | AtGoal | PressButtonCall ] = [
                    # ("move", (t_now, t_move_end), start_loc, next_loc),
                    *at_button,
                    *[ ("press_button", (x[ 1 ], x[ 2 ], x[ 3 ], x[ 4 ]), x[ 0 ]) for x in
                        zip(
                                buttons_needed_lst, button_start_time_points,
                                gate_open_time_points, gate_last_open_time_points, gate_close_time_points,
                        ) ],
                    temporal_goal,
                ]

                if CI.update_chronicle(
                        new_reference_chronicle, value_chronicle, change_assertion_lst, persistence_assertion_lst,
                        temporal_constraint_lst, temporal_restoration_tup=temporal_restoration_tup,
                        change_update_dict=change_update_dict, persistence_update_dict=persistence_update_dict,
                ):

                    restoration_tup: RestorationTuple = (new_reference_chronicle, temporal_restoration_tup)
                    method_output: TemporalMethodOutput = (restoration_tup, subgoal_lst)  # type: ignore
                    yield method_output
                    # break


# at patient stabilize
def tgm_base_stabilize(
        reference_chronicle: ButtonMazeReferenceChronicle, value_chronicle: ButtonMazeValueChronicle,
        temporal_goal: StabilizeGoal,
) -> Iterator[ TemporalMethodOutput ]:
    # localize variables
    t_e: int = temporal_goal[ 0 ]
    predicate: str = temporal_goal[ 1 ]
    goal_patient: Patient = temporal_goal[ 2 ]
    bool_val: bool = temporal_goal[ -1 ]
    temporal_network: TemporalNetwork = value_chronicle.temporal_network
    locations = value_chronicle.domain_objects[ "locations" ]
    patient_loc = value_chronicle.rigid_relations.patient_at[ goal_patient ]
    assert predicate == "is_stable" and bool_val == True
    # object constraints
    t_now = reference_chronicle.t_ordered[ -1 ]
    # t_0 = min_stn.get_n_new_time_point_labels( 1 )[ 0 ]
    # agent is at patient
    if CI.verify_object_assertion_list(
            reference_chronicle,
            value_chronicle,
            [
                (t_now, "at", patient_loc, True),
            ],
    ):
        for use_safe in [ False ]:
            # temporal constraints
            temporal_constraint_lst: List[ TemporalConstraint ] = [
                (t_e, "==", t_now, 1),
            ]
            if use_safe:
                # temporal_constraint_lst += CI.get_safe_temporal_constraint_list(
                #         (t_now, "at", patient_loc, True),
                #         reference_chronicle,
                #         value_chronicle,
                # )
                temporal_constraint_lst += CI.get_safe_temporal_constraint_list(
                        (t_e, "at", patient_loc, True),
                        reference_chronicle,
                        value_chronicle,
                )
            # change assertions
            change_assertion_lst: List[ ObjectVarChange ] = [ ]
            # persistence assertions
            persistence_assertion_lst: List[ ObjectVarPersistence ] = [
                (t_now, t_e, "at", patient_loc, True),
                *[ (t_now, t_e, "at", x, False) for x in filter( lambda x: x != patient_loc, locations ) ],
                (t_e, t_e, "is_stable", goal_patient, True),
            ]
            # initialize rollback data structures
            temporal_restoration_tup: TemporalRestorationTuple = ([ ], [ ], [ ])
            change_update_dict = { }
            persistence_update_dict = { }
            new_reference_chronicle = reference_chronicle.copy()
            if CI.update_chronicle(
                    new_reference_chronicle, value_chronicle, change_assertion_lst, persistence_assertion_lst,
                    temporal_constraint_lst, temporal_restoration_tup=temporal_restoration_tup,
                    change_update_dict=change_update_dict, persistence_update_dict=persistence_update_dict,
            ):
                # define list of subgoals

                subgoal_lst: List[ StabilizeCall ] = [ ("stabilize", (t_now, t_e), goal_patient) ]
                restoration_tup: RestorationTuple = (new_reference_chronicle, temporal_restoration_tup)
                method_output: TemporalMethodOutput = (restoration_tup, subgoal_lst)  # type: ignore
                yield method_output
                # break

# navigate and stabilize patient
def tgm_navigate_and_stabilize(
        reference_chronicle: ButtonMazeReferenceChronicle, value_chronicle: ButtonMazeValueChronicle,
        temporal_goal: StabilizeGoal,
) -> Iterator[ TemporalMethodOutput ]:
    # localize variables
    t_e: int = temporal_goal[ 0 ]
    predicate: str = temporal_goal[ 1 ]
    goal_patient: Patient = temporal_goal[ 2 ]
    bool_val: bool = temporal_goal[ -1 ]
    temporal_network: TemporalNetwork = value_chronicle.temporal_network
    locations = value_chronicle.domain_objects[ "locations" ]
    patient_loc = value_chronicle.rigid_relations.patient_at[ goal_patient ]
    assert predicate == "is_stable" and bool_val == True
    # object constraints
    t_now = reference_chronicle.t_ordered[ -1 ]
    t_a = temporal_network.get_n_new_time_point_labels( 1 )[ 0 ]
    # t_0 = min_stn.get_n_new_time_point_labels( 1 )[ 0 ]
    # agent is at patient
    if not CI.verify_object_assertion_list(
            reference_chronicle,
            value_chronicle,
            [
                (t_now, "at", patient_loc, True),
            ],
    ):
        for use_safe in [ True, False ]:
            # temporal constraints
            temporal_constraint_lst: List[ TemporalConstraint ] = [
                (t_e, ">", t_a, 0),
                (t_a, ">", t_now, 0),
            ]
            if use_safe:
                # agent stays with the patient from t_a to t_e, keep that apart from stays with other patients
                safe_constraint_lst = CI.get_safe_temporal_constraint_list(
                        (t_a, "at", patient_loc, True), reference_chronicle, value_chronicle, end_time_point=t_e,
                )
                # nothing to separate, identical to the attempt without
                if safe_constraint_lst == [ ]:
                    continue
                temporal_constraint_lst += safe_constraint_lst

            # change assertions
            change_assertion_lst: List[ ObjectVarChange ] = [ ]
            # persistence assertions
            persistence_assertion_lst: List[ ObjectVarPersistence ] = [
                (t_a, t_e, "at", patient_loc, True),
                *[ (t_a, t_e, "at", x, False) for x in filter( lambda x: x != patient_loc, locations ) ],
                (t_e, t_e, "is_stable", goal_patient, True),
            ]
            # initialize rollback data structures
            temporal_restoration_tup: TemporalRestorationTuple = ([ ], [ ], [ ])
            change_update_dict = { }
            persistence_update_dict = { }
            new_reference_chronicle = reference_chronicle.copy()
            if CI.update_chronicle(
                    new_reference_chronicle, value_chronicle, change_assertion_lst, persistence_assertion_lst,
                    temporal_constraint_lst, temporal_restoration_tup=temporal_restoration_tup,
                    change_update_dict=change_update_dict, persistence_update_dict=persistence_update_dict,
            ):
                # define list of subgoals

                subgoal_lst: List[ AtGoal | StabilizeCall ] = [
                    (t_a, "at", patient_loc, True),
                    ("stabilize", (t_a, t_e), goal_patient),
                ]
                restoration_tup: RestorationTuple = (new_reference_chronicle, temporal_restoration_tup)
                method_output: TemporalMethodOutput = (restoration_tup, subgoal_lst)  # type: ignore
                yield method_output
                # break


temporal_methods_instance.declare_temporal_goal_methods(
        "at", [ tgm_navigate_base, tgm_navigate_with_button ],  # type: ignore
)
temporal_methods_instance.declare_temporal_goal_methods(
        "is_stable", [ tgm_base_stabilize, tgm_navigate_and_stabilize ],  # type: ignore
)

temporal_methods_instance.declare_temporal_goal_methods(
        "is_organized", [ tgm_organize_stabilization_goals ],
)  # type: ignore
# ******************************************    Demo / Test Routine         ****************************************** #
if __name__ == '__main__':
    raise NotImplementedError( "Test run / Demo routine for Temporal Blocks World not implemented." )

"""
Author(s): Paul Zaidins
Repository: https://github.com/pzaidins2/IPyHOPPER.git
Organization: University of Maryland at College Park
"""
