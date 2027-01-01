#!/usr/bin/env python
"""
File Description: File used for definition of IPyHOP Class.
"""

# ******************************************    Libraries to be imported    ****************************************** #

from __future__ import division, division, print_function, print_function

import keyword
import re
from copy import deepcopy
from heapq import heappop, heappush
from typing import Any, Dict, Hashable, Iterator, List, Optional, Set, Tuple, Union, cast

from networkx import DiGraph, ancestors, bfs_successors, descendants, dfs_preorder_nodes, dfs_successors, is_tree, \
    neighbors

from ipyhop.actions import Actions
from ipyhop.chronicle import ChronicleInterface, ReferenceChronicle, RestorationTuple, ValueChronicle
from ipyhop.methods import Methods
from ipyhop.mulitgoal import MultiGoal
from ipyhop.state import State
from ipyhop.temporal import TOCSpecTuple, TemporalConstraint, TemporalNetwork, TemporalRestorationTuple
from ipyhop.temporal_actions import TemporalActionCall, TemporalActionOutput, TemporalGoal, \
    TemporalSingletonAction
from ipyhop.temporal_methods import TemporalMethodOutput

CI = ChronicleInterface()
default_separation_condition_tup = ("==", "<")
# ******************************************    Class Declaration Start     ****************************************** #
class IPyHOP(object):
    """
    IPyHOP uses HTN methods to decompose tasks into smaller and smaller subtasks, until it finds tasks that
    correspond directly to actions.

    *   planner = IPyHOP(methods, actions) tells IPyHOP to create a IPyHOP planner object.
        To plan using the planner, you should use planner.plan(state, task_list).
    """

    def __init__(self, methods: Methods, actions: Actions, verbose: Optional[int]=0 ):
        """
        IPyHOP Constructor.

        :param methods: An instance of Methods class containing the collection of methods in the planning domain.
        :param actions: An instance of Actions class containing the collection of actions in the planning domain.
        :param verbose: [Optional] Intended default verbosity, currently ignored (see limitations).
        :return: None

        Assumptions: methods and actions are either both temporal or both atemporal.
        Limitations: verbose has no effect here, the default verbosity is always 3.
        """
        self.methods = methods
        self.actions = actions
        self.state = None
        self.task_list = []
        self.sol_plan = []
        # time of every time point label in the last temporal plan, None if there is no such plan
        # sol_plan keeps the labels, so together they tell when each action happens
        self.schedule_dict: Optional[ Dict[ int, int ] ] = None
        # id of the node that added each change and persistence, by predicate and in the same order as value_chronicle
        # plan() builds these from the chronicles it is given, None if there was no temporal planning
        # entries past the lengths in self.state are left from backtracking
        self.change_node_ids: Optional[ Dict[ str, List[ int ] ] ] = None
        self.persistence_node_ids: Optional[ Dict[ str, List[ int ] ] ] = None
        # same for each constraint, in the same order as constraint_lst of the temporal network
        self.constraint_node_ids: Optional[ List[ int ] ] = None
        self.sol_tree = DiGraph()
        self.blacklist = set()
        self.iterations = None

        self.max_node_id = None

        self._verbose = 3  # temp change

        self.id_counter = 0
        self.node_expansions = 0
        self.depth_step_size=None
        self.max_depth = None

        # when True will perform branch cycle checking, when False will not
        self.branch_cycle_check_flag = False
        # whether temporal planning skips situations that have already failed, can be turned off to compare
        self.skip_failed_situations: bool = True
        # descriptions of the situations that have failed in the current search, see _describe_situation
        self.failed_situations: Set[ Tuple ] = set()


        # temporal planning additions
        # temporal planning can't use tree dfs ordering
        # if temporal, when node is visited add to the list
        # during back tracking, use the list to determine which node to go to
        # root has node id 0 and is first element of visitation list
        self.node_id_visit_order: List[ int ] = [ 0 ]

        """ 
        Planning cycle
        when selecting goals or time points do so using semisort on temporal network
        1) take input list of temporal goals, add new time points to unordered time points
        2) add t_s and t_e as the first and last time point in the plan
        3) current time, t_now, is set to t_s, let any time point t_now or later be pending time points
        4) if any singleton action exists at a pending time point, resolve it
        5) if any action starting at a pending time point exists, reduce to singleton actions
        6) if any goal has not been expanded, decompose prioritizing goals by 
        7) if any time point is unordered, add to ordering as == to t_now (said time point is now pending)
        8) if any time point is unordered, add to ordering as < to t_now, then set that time point to t_now
        9) if none of the above are possible, back track to previous node; if no previous node planning as failed
        10) if there are no open goals, actions, or singleton actions terminate with success
        
        """

    _t_type = List[ Tuple ]
    _m_type = Optional[Methods]
    _op_type = Optional[Actions]
    _p_type = Union[List[Tuple[str]], bool]
    # group 0: node id
    # group 1: task/action string
    # group 2: child node ids
    re_shop_top_level = re.compile( r"^([0-9]+?)\s\((.+?)\)(\s->\s)?(.*?)$",
                                    flags=re.MULTILINE | re.DOTALL )
    # group 5
    re_task = re.compile( r"(.+?)(?=\s|$)",
                          flags=re.MULTILINE | re.DOTALL )



    # ******************************        Class Method Declaration        ****************************************** #
    def plan(self, state: State, task_list: _t_type, methods: _m_type = None, actions: _op_type = None,
             value_chronicle: Optional[ ValueChronicle ] = None, verbose: Optional[int] = None, initial_max_depth: Optional[int]=None,
             depth_step_size: Optional[int]=None) -> Optional[ List[ Tuple ] ]:

        """
        IPyHOP.plan(state_1, tasks) tells IPyHOP to find a plan for accomplishing the task_list (a list of tasks)
        *tasks*, starting from an initial state *state_1*, using whatever methods and actions IPyHOP was constructed
        with.

        Optionally, instances of Methods class and/or Actions class can be passed into methods and actions
        respectively to replace the methods and actions IPyHOP uses for solving the planning problem.

        Additionally, you can add an optional argument called 'verbose' that tells IPyHOP how much debugging printout
        it should provide:
            * if verbose = 0 (the default), IPyHOP returns the solution but prints nothing;
            * if verbose = 1, it prints the initial parameters and the answer;
            * if verbose = 2, it also prints a message on each iteration;
            * if verbose = 3, it also prints info about what it's computing.

        :param state: An instance of State class containing the collection of variable bindings representing
            the current/initial state in the planning problem.
        :param task_list: A list of tasks that need to be accomplished in the planning problem.
        :param methods: [Optional] An instance of Methods class containing the collection of methods in the
            planning domain.
        :param actions: [Optional] An instance of Actions class containing the collection of actions in the
            planning domain.
        :param value_chronicle: [Optional] Facts and temporal network for temporal planning, None for atemporal
            planning. It is changed during planning.
        :param verbose: [Optional] An integer specifying the level of verbosity for IPyHOP.
        :param initial_max_depth: [Optional] Depth limit of the solution tree for the first attempt, None to use
            depth_step_size.
        :param depth_step_size: [Optional] How much to raise the depth limit after a failed attempt, None for a single
            attempt.
        :return: The plan as a list of actions, or None if no plan was found. An empty list means that nothing has to be
            done. In a temporal plan the time point labels are replaced by times. The time of each label
            is kept in self.schedule_dict, which is None after atemporal planning or if no plan was found.

        Assumptions: for temporal planning, methods and actions are temporal, state is the reference chronicle that
            belongs to value_chronicle, and time point 0 is the first time point.
        Limitations: the search is not bounded, so a hard or unsolvable problem can run for a very long time. Some debug
            output is printed even if verbose is 0.
        """

        # handle temporal flagging
        self.is_temporal = False
        self.methods = self.methods if methods is None else methods
        self.actions = self.actions if actions is None else actions
        how_many_temporal = sum(
                [
                    self.actions.is_temporal, self.methods.is_temporal,
                    value_chronicle is not None,
                ],
        )
        print(
                [
                    self.actions.is_temporal, self.methods.is_temporal,
                    value_chronicle is not None,
                ],
        )
        self.value_chronicle = value_chronicle
        if how_many_temporal == 3:
            self.is_temporal = True

        # catch case of mixed temporal and atemporal
        elif how_many_temporal > 0 and how_many_temporal < 3:
            raise (TypeError(
                    "Temporal methods, temporal actions, and the value chronicle parameter cannot be used separately",
            ))
        self.state = state.copy()
        self.task_list = deepcopy(task_list)

        if verbose is None:
            verbose = self._verbose
        self.depth_step_size=depth_step_size
        self.max_depth=initial_max_depth if initial_max_depth is not None else depth_step_size
        self.iterations = 0

        if verbose > 0:
            run_info = '**IPyHOP, verbose = {verbosity}: **\n\tstate = {state}\n\ttasks/goals = {task_list}.'
            print(run_info.format(verbosity=verbose, state=self.state.__name__, task_list=task_list))

        self.sol_plan = []
        # a failed run must not leave the times of an earlier plan behind
        self.schedule_dict = None
        self.change_node_ids = None
        self.persistence_node_ids = None
        self.constraint_node_ids = None
        if self.is_temporal:
            # assertions in the input chronicles were not added by an action or method, so they belong to the root (0)
            self.change_node_ids = { k: [ 0 ] * n for k, n in self.state.changes.items() }
            self.persistence_node_ids = { k: [ 0 ] * n for k, n in self.state.persistences.items() }
            # constraints may have been added after the reference chronicle was made
            self.state.temporal_constraints = len( value_chronicle.temporal_network.constraint_lst )
            self.constraint_node_ids = [ 0 ] * self.state.temporal_constraints
        self.sol_tree = DiGraph()
        # what failed for another problem can work for this one
        self.failed_situations = set()

        self.node_id_visit_order: List[ int ] = [ 0 ]
        _id = 0
        self.max_node_id = _id
        parent_node_id = _id
        self.sol_tree.add_node(
                _id, info=('root',), type='NA',
                status='C', next_node_id_iter=None, next_node_id=None, depth=0, state=state.copy()
        )
        # assign TOC node to every time point as root child
        toc_lst = [ ]
        if self.is_temporal:
            # unordered time points should be open
            t_unordered: List[ int ] = self.state.t_unordered
            toc_lst: List[ TOCSpecTuple ] = [ ("TOC", x) for x in t_unordered ]
            # ordered time points should be closed
            t_ordered: List[ int ] = self.state.t_ordered
            toc_lst += [ ("TOC", x) for x in t_ordered ]
        _id = self._add_nodes_and_edges( _id, self.task_list + toc_lst )
        # mark ordered time points as closed
        if self.is_temporal:
            for node_id in self.sol_tree.nodes:
                node = self.sol_tree.nodes[ node_id ]
                if node[ "type" ] == "TOC":
                    if node[ "info" ][ 1 ] in t_ordered:
                        node[ "status" ] = "C"
        print( [ self.sol_tree.nodes[ x ][ "info" ] for x in self.sol_tree.nodes ] )
        while True:
            # if solution tree root node is open then planning failed
            # this only occurs when the next_node_iter for the root is exhausted, so backtracking opens the root node
            if self.sol_tree.nodes[ 0 ][ 'status' ] == 'O':
                print( "No valid plan found" )
                return None

            self.iterations += self._planning( parent_node_id )
            assert is_tree( self.sol_tree ), "Error! Solution graph is not a tree."


            # Store the planning solution as a list of actions to be executed.
            for node_id in dfs_preorder_nodes(self.sol_tree, source=0):
                if self.sol_tree.nodes[node_id]['type'] == 'A':
                    self.sol_plan.append( self.sol_tree.nodes[node_id]['info'] )
            # if only root remains we need to increase max depth and try again
            if len(self.sol_tree.nodes) > 1 or depth_step_size is None:
                break
            elif verbose>0:
                print( "No solution for max depth of " + str(self.max_depth))
                print( "Increasing max depth to " + str( self.max_depth + self.depth_step_size ) )
            _id = self._add_nodes_and_edges( 0, self.task_list )

        # the search ends with an open root if it failed, an empty plan would look like there is nothing to do
        if self.sol_tree.nodes[ 0 ][ 'status' ] == 'O':
            print( "No valid plan found" )
            return None

        if not self.is_temporal:
            dfs_preorder_lst = [ *dfs_preorder_nodes( self.sol_tree, source=0 ) ]
            assert self.node_id_visit_order == dfs_preorder_lst
        if self.is_temporal:
            scheduled_plan, self.schedule_dict = self.schedule_plan(
                    self.sol_tree, value_chronicle.temporal_network,
            )
            return scheduled_plan
        else:
            return self.sol_plan

    # ******************************        Class Method Declaration        ****************************************** #
    # given a solution tree and the corresponding temporal network return a sechduled plan
    # time point labels are exchanged with real time
    # the earliest possible time is assigned to each label
    # a dictionary is also returned such that every time point label is a key and the
    # corresponding value is the assigned time
    def schedule_plan(self, sol_tree: DiGraph, temporal_network: TemporalNetwork) -> Tuple[
        List[ Tuple ], Dict[ int, int ] ]:
        # initialization
        schedule_dict: Dict[ int, int ] = dict()
        min_t: int = temporal_network.t_min
        max_t: int = temporal_network.t_max
        # get plan with time point labels
        unscheduled_plan: List[ Tuple ] = [ sol_tree.nodes[ x ][ "info" ] for x in
            filter( lambda x: sol_tree.nodes[ x ][ "type" ] == "A", dfs_preorder_nodes( sol_tree, source=0 ) ) ]
        # use edge information to assign time values
        schedule_dict = temporal_network.assign_values_to_time_points()
        # replace values in unscheduled plan according to the dict
        print( unscheduled_plan )
        scheduled_plan: List[ Tuple ] = [
            (x[ 0 ], tuple( map( lambda y: schedule_dict[ y ], x[ 1 ] ) ), *x[ 2: ]) for x in
            unscheduled_plan ]
        scheduled_plan = [ *set( scheduled_plan ) ]
        scheduled_plan.sort()
        scheduled_plan.sort( key=lambda x: x[ 1 ] )

        return (scheduled_plan, schedule_dict)

    # ******************************        Class Method Declaration        ****************************************** #
    # returns the node id of the next element to be expanded
    # for atemporal planning this is done in dfs order
    # for temporal planning, all open nodes in the frontier are candidates
    # parameters:
    #   _iter: iteration number, not used
    #   reference_chronicle: how much of value_chronicle is in effect, its last ordered time point is the current time
    #   value_chronicle: facts and temporal network for temporal planning, None for atemporal planning
    # returns: iterator of ids of open nodes in the order to try them, empty if the current state is a dead end
    # assumptions: every action takes at least one time unit, so what is due now can be resolved before anything later
    # limitations: an open goal from before the current time is a dead end unless it held at its own time
    #   some debug output is always printed
    def select_next_open_node(
            self, _iter: int, reference_chronicle: ReferenceChronicle,
            value_chronicle: Optional[ ValueChronicle ],
    ) -> Iterator[ int ]:
        # Get the first Open node from the immediate successors of parent node. (using BFS)
        # NEEDS CHANGES
        # time point ordering (new node type?, method that adds time point to ordering, semisort selection) x
        # time advancing (new node type?, method that changes t_now and adds temporal constraint for immediate x
        # prior time point in ordering, is there a principled way to do this?) x
        # change how nodes are selected for expansion x
        # change back track to restore temporal network x
        curr_node_id = None
        sol_tree = self.sol_tree
        node_id_visit_order = self.node_id_visit_order
        # select next node to attempt
        if self.is_temporal and value_chronicle is not None:
            temporal_network = value_chronicle.temporal_network
            t_ordered: List[ int ] = [ *reference_chronicle.t_ordered ]
            t_now = t_ordered[ -1 ]
            # node must be open
            open_frontier_node_tup_filter: Iterator[ Tuple[ Hashable, int ] ] = filter(
                    lambda x: sol_tree.nodes[ x ][ "status" ] == "O", sol_tree.nodes,
            )

            # filter/sort nodes by the following:
            # node type order [TSA < A < G] (t_now) < G < TOC (only for time points that have no
            # mandatory preceding time point in t_unordered, any other would fail)
            # MAY BENEFIT FROM ADDITIONAL ORDERING

            # filter TOC nodes to only those that could be next time point
            # stable sort
            stn: TemporalNetwork = value_chronicle.temporal_network
            # only allow for last ordered time point (t_now)
            # potentially from unordered time points
            t_unordered: List[ int ] = [ *reference_chronicle.t_unordered ]
            potential_time_points = stn.get_potential_next_time_points( t_unordered )
            # print( "UNORDERED TIME POINTS" )
            # print( t_unordered )
            print( "POTENTIAL TIME POINTS" )
            print( potential_time_points )

            print( "TEMPORAL NETWORK" )
            print( temporal_network.min_stn.edges.data() )

            # track node id, anchoring time point, type
            node_id_anchor_time_point_tup_lst: List[ Tuple[ int, int, int ] ] = [ ]
            # goals from before t_now that held at their own time, and their VG nodes
            achieved_id_lst: List[ int ] = [ ]
            for node_id in open_frontier_node_tup_filter:
                node = sol_tree.nodes[ node_id ]
                node_type: str = node[ "type" ]
                node_info = node[ "info" ]
                node_group: int = None
                keep_flag = False
                # only temporal singleton actions for the current time point
                if node_type == "TSA":
                    anchor_idx = 1
                    node_group = 0
                    anchor_tp = node_info[ anchor_idx ]
                    # only care if TSA has anchor tp equal to t_now
                    if temporal_network.is_strictly_equal( anchor_tp, t_now ):
                        keep_flag = True

                # high priority to actions
                elif node_type == "A":
                    anchor_idx = 0
                    anchor_tp = node_info[ 1 ][ anchor_idx ]
                    # block effectively identical actions
                    # all nodes of tree except current node
                    print( "ACTION DUPLICATE CHECK" )
                    tree_nodes_minus_curr: Iterator[ int ] = filter(
                            lambda x: x != node_id, sol_tree.nodes,
                    )
                    # tree_nodes_minus_curr_lst = [ *tree_nodes_minus_curr ]
                    # print( tree_nodes_minus_curr_lst )
                    node_gen: Iterator[ Dict ] = (sol_tree.nodes[ x ] for x in
                        tree_nodes_minus_curr)
                    # actions besides current node
                    action_node_gen: Iterator[ Dict ] = filter(
                            lambda x: x[ "type" ] == "A", node_gen,
                    )
                    # action_node_lst = [ *action_node_gen ]
                    # print( action_node_lst )
                    # action info
                    action_info_gen: Iterator[ Tuple ] = map(
                            lambda x: x[ "info" ], action_node_gen,
                    )
                    # action_info_lst = [ *action_info_gen ]
                    # print( action_info_lst )
                    # other actions in solution tree with same args (ignoring
                    # timepoints)
                    action_args_no_tp: Tuple = (
                        node_info[ 0 ], node_info[ 2: ],
                    )
                    potential_duplicate_args_action_gen: Iterator[ Tuple ] = filter(
                            lambda x: (x[ 0 ], x[ 2: ]) == action_args_no_tp,
                            action_info_gen,
                    )
                    # potential_duplicate_args_action_lst = [ *potential_duplicate_args_action_gen ]
                    # print( potential_duplicate_args_action_lst )
                    # also exactly equal time point values
                    curr_node_tps: Tuple[ int ] = node_info[ 1 ]
                    is_strictly_equal = (
                        value_chronicle.temporal_network.is_strictly_equal)
                    all_tps_match = lambda x: all(
                            map( is_strictly_equal, x, curr_node_tps ),
                    )
                    is_exact_match: Iterator[ bool ] = map(
                            lambda x: all_tps_match( x[ 1 ] ),
                            potential_duplicate_args_action_gen,
                    )
                    # another action is a copy of this one, force failure
                    if any( is_exact_match ):
                        print( "REPEATED ACTION" )
                        print( node_info )
                        return

                    # prioritize actions now
                    if temporal_network.is_strictly_equal( anchor_tp, t_now ):
                        node_group = 2

                    else:
                        node_group = 4
                    keep_flag = True
                # high priority to goals for t_now, else medium priority
                elif node_type == "G":
                    print( "PREV NODE GOAL CHECK" )
                    anchor_idx = 0
                    anchor_tp = node_info[ anchor_idx ]
                    # block if previous node is parent and identical time point value
                    prev_node_id = node_id_visit_order[ -1 ]
                    prev_node_info = sol_tree.nodes[ prev_node_id ][ "info" ]
                    print( prev_node_id, prev_node_info )
                    print( node_id, node_info )
                    # block
                    print( [ (x, sol_tree.nodes[ x ][ "info" ]) for x in sol_tree.successors( prev_node_id ) ] )
                    if node_id in sol_tree.successors( prev_node_id ):

                        prev_time_point = prev_node_info[ anchor_idx ]

                        # check if time point value must be equal
                        if temporal_network.is_strictly_equal( prev_time_point, anchor_tp ):
                            # check if goals match beyond time point label
                            if prev_node_info[ 1: ] == node_info[ 1: ]:
                                continue

                    # otherwise keep and prioritize goals for t_now
                    keep_flag = True

                    if temporal_network.is_strictly_equal( anchor_tp, t_now ):
                        node_group = 3
                    else:
                        node_group = 5
                # temporal ordering choices should only be considered if they have no timepoint in t_unordered
                # that must precede them, if criteria met low priority
                elif node_type == "TOC":
                    anchor_idx = 1
                    anchor_tp = node_info[ anchor_idx ]
                    if anchor_tp in potential_time_points:
                        keep_flag = True
                        node_group = 6
                # goal verification nodes
                # only choose if parent goal anchoring time point is t_now
                # for those maximum priority
                elif node_type == "VG":
                    parent_node_id = next( sol_tree.predecessors( node_id ) )
                    parent_node_info = sol_tree.nodes[ parent_node_id ][ "info" ]
                    anchor_idx = 0
                    anchor_tp = parent_node_info[ anchor_idx ]
                    if temporal_network.is_strictly_equal( anchor_tp, t_now ):
                        keep_flag = True
                        node_group = 1
                else:
                    # print( node_info )
                    raise (ValueError( "Invalid node type for temporal planning: " + node_type ))
                # the past cannot be altered, so all that can be resolved is a goal that already held at its own time
                # only repair reopens such goals, because what their method added after that time can still break
                if temporal_network.is_strictly_less_than( anchor_tp, t_now ):
                    past_goal = node_info if node_type == "G" else parent_node_info if node_type == "VG" else None
                    if past_goal is None or not CI.verify_object_assertion(
                            reference_chronicle, value_chronicle, past_goal,
                    ):
                        return
                    achieved_id_lst.append( node_id )
                    continue
                if keep_flag:
                    node_id_anchor_time_point_tup_lst.append( (node_id, anchor_tp, node_group) )
            # these are forced steps and not choices, nothing that is done from now on affects them
            if achieved_id_lst != [ ]:
                yield achieved_id_lst[ 0 ]
                return
            # print( node_id_anchor_time_point_tup_lst )
            # favor lower depth nodes
            node_id_anchor_time_point_tup_lst.sort( key=lambda x: sol_tree.nodes[ x[ 0 ] ][ "depth" ] )
            # sort TSA < A < G (t_now) < G (other) < TOC
            node_id_anchor_time_point_tup_lst.sort( key=lambda x: x[ 2 ] )
            # favor anchoring time points in t_ordered, then by index in potential time points and then
            # everything else
            node_id_anchor_time_point_tup_lst.sort(
                    key=lambda x: potential_time_points.index( x[ 1 ] ) if x[ 1 ] in potential_time_points else (
                        -1 if x[ 1 ] in t_ordered else len(
                                potential_time_points,
                        )
                    ),
            )
            # favor ordering time points that must be t_now
            node_id_anchor_time_point_tup_lst.sort(
                    key=lambda x: (0 if (
                            sol_tree.nodes[ x[ 0 ] ][ "type" ] == "A" and is_strictly_equal( x[ 1 ], t_now )) else 1),

            )
            # anything anchored at t_now has to be resolved at t_now, so it is a forced step and not a choice
            # take these in the order effects, actions, goals, verifications, time points and consider nothing else
            # if one cannot be resolved then no other ordering can help and the current state is a dead end
            forced_rank = { "TSA": 0, "A": 1, "G": 2, "VG": 3, "TOC": 4 }
            forced_lst = [ x for x in node_id_anchor_time_point_tup_lst if
                temporal_network.is_strictly_equal( x[ 1 ], t_now ) ]
            if forced_lst != [ ]:
                first_type = min( (sol_tree.nodes[ x[ 0 ] ][ "type" ] for x in forced_lst), key=forced_rank.get )
                forced_lst = [ x for x in forced_lst if sol_tree.nodes[ x[ 0 ] ][ "type" ] == first_type ]
                # resolving one goal may be what makes another hold
                node_id_anchor_time_point_tup_lst = forced_lst if first_type == "G" else forced_lst[ :1 ]
            print( "NEXT NODE CANDIDATES" )
            print( [ sol_tree.nodes[ x[ 0 ] ][ "info" ] for x in node_id_anchor_time_point_tup_lst ] )

            # node_id_anchor_time_point_tup_lst.sort( key=lambda x: x[ 2 ] )
            for node_id_anchor_time_point_tup in node_id_anchor_time_point_tup_lst:
                if self._verbose > 1:
                    print(
                            'Refining Node {}:\n {}'.format(
                                    node_id_anchor_time_point_tup[ 0 ],
                                    repr( sol_tree.nodes[ node_id_anchor_time_point_tup[ 0 ] ][ 'info' ] ),

                            ),
                    )
                yield cast( int, node_id_anchor_time_point_tup[ 0 ] )


        # expand nodes in dfs order for atemporal planning
        else:
            # print( "atemporal" )
            for node_id in dfs_preorder_nodes( sol_tree, source=0 ):
                node = sol_tree.nodes[ node_id ]
                if node[ 'status' ] == "O":
                    curr_node_id = cast( int, node_id )
                    if self._verbose > 1:
                        print(
                                'Refining Node {}:\n {}'.format(
                                        curr_node_id,
                                        str( sol_tree.nodes[ curr_node_id ][ 'info' ] ),
                                )
                        ),
                    yield curr_node_id
                    break

    # ******************************        Class Method Declaration        ****************************************** #
    # describe everything that the rest of the search depends on, without using the labels of time points
    # if two situations have equal descriptions, they only differ in their labels: there is a one to one mapping between
    # the labels under which everything below is the same, so whatever fails in one also fails in the other
    # example: the agent goes 0 -> 1 -> 0 in one branch and waits in another, both are at 0 at time 2
    #   the descriptions differ, because the changes of the agent's location are part of them
    #   if the same way is found through another order of the same choices, the descriptions are equal
    # parameters:
    #   state: how much of the value chronicle is in effect, and which time points are placed
    # returns: tuple of nested tuples, to be compared with other descriptions by ==
    # assumptions: temporal planning, and state belongs to the current solution tree and value chronicle
    #   methods and actions only depend on their arguments, the facts, the bounds between time points, and which time
    #   points are the first and the current one, not on the numbers used as labels or on anything outside the planner
    #   arguments of facts, goals and actions can be hashed
    # limitations: some situations that are really equal get different descriptions, they are then searched again
    #   this happens if facts were added in another order, or if time points cannot be told apart by their use
    def _describe_situation( self, state: ReferenceChronicle ) -> Tuple:
        sol_tree: DiGraph = self.sol_tree
        nodes = sol_tree.nodes
        value_chronicle: ValueChronicle = self.value_chronicle
        stn: TemporalNetwork = value_chronicle.temporal_network
        start: int = state.t_ordered[ 0 ]
        now: int = state.t_ordered[ -1 ]

        # smallest and largest time between two time points, None if they are not linked
        def get_bounds( x: int, y: int ) -> Optional[ Tuple[ int, int ] ]:
            return (0, 0) if x == y else stn.get_offset_bounds( x, y )

        # STEP 1: collect everything that matters, as (kind, labels, rest) with the labels separate from the rest
        # what is still to do, in any order because the order of the nodes only decides what is tried first
        node_entries: List[ Tuple ] = [ ]
        last_id: int = self.node_id_visit_order[ -1 ]
        last_node: Dict = nodes[ last_id ]
        for node_id in nodes:
            node: Dict = nodes[ node_id ]
            node_type: str = node[ "type" ]
            info: Tuple = node[ "info" ]
            is_open: bool = node[ "status" ] == "O"

            # an action is (name, labels, *args)
            # finished ones matter as well, because an action that is an exact copy of another one is not allowed
            if node_type == "A":
                node_entries.append( ("A", info[ 1 ], (is_open, info[ 0 ], info[ 2: ])) )
            # other nodes that are closed are done, what they added is part of the facts
            elif not is_open:
                continue
            # a goal is (label, *fact)
            elif node_type == "G":
                # a goal that only repeats the goal refined just before it cannot be selected next, but it can be later
                is_repeat: bool = (
                        last_node[ "type" ] == "G" and sol_tree.has_edge( last_id, node_id ) and
                        last_node[ "info" ][ 1: ] == info[ 1: ] and
                        get_bounds( last_node[ "info" ][ 0 ], info[ 0 ] ) == (0, 0)
                )
                node_entries.append( ("G", (info[ 0 ],), (info[ 1: ], is_repeat, len( node[ "available_methods" ] ))) )
            # a time point that is still to be placed is ("TOC", label)
            elif node_type == "TOC":
                node_entries.append( ("TOC", (info[ 1 ],), tuple( node[ "seperation_condition_lst" ] )) )
            # effects of an action are ("TSA", label, changes), and a change is (label, *fact)
            elif node_type == "TSA":
                change_lst: List[ Tuple ] = info[ 2 ]
                node_entries.append(
                        ("TSA", (info[ 1 ], *(x[ 0 ] for x in change_lst)), tuple( x[ 1: ] for x in change_lst ))
                )
            # a goal that is still to be verified is described by the goal itself, which is the parent
            elif node_type == "VG":
                goal: Tuple = nodes[ next( sol_tree.predecessors( node_id ) ) ][ "info" ]
                node_entries.append( ("VG", (goal[ 0 ],), goal[ 1: ]) )
            # a node type that is added later must not be left out without anyone noticing
            else:
                raise (ValueError( "Invalid node type for temporal planning: " + node_type ))

        # the facts in effect, in the order they were added because a method can look at the first or the last entry
        fact_entries: List[ Tuple ] = [ ("start", (start,), ()), ("now", (now,), ()) ]
        for predicate, count in state.changes.items():
            # a change is (label, *fact)
            fact_entries += [ ("change", x[ :1 ], x[ 1: ]) for x in value_chronicle.changes[ predicate ][ :count ] ]
        for predicate, count in state.persistences.items():
            # a persistence is (start label, end label, *fact)
            for owner_id, x in zip(
                    self.persistence_node_ids[ predicate ][ :count ],
                    value_chronicle.persistences[ predicate ][ :count ],
            ):
                # _unsupported_ids does not check persistences of the root and of started actions
                is_checked: bool = owner_id != 0 and not nodes[ owner_id ].get( "started", False )
                fact_entries.append( ("persistence", x[ :2 ], (x[ 2: ], is_checked)) )

        # STEP 2: give each label a number that only depends on what the time point is used for
        # a label that nothing uses is left out: it is placed already, and no later step looks at it
        uses: Dict[ int, List[ str ] ] = { }
        for entries, is_ordered in ((node_entries, False), (fact_entries, True)):
            for i, (kind, labels, rest) in enumerate( entries ):
                for position, label in enumerate( labels ):
                    # the times of the other labels in the entry help to tell similar time points apart
                    times: List = [ get_bounds( start, x ) for x in labels ]
                    use: Tuple = (kind, i if is_ordered else -1, position, rest, times)
                    uses.setdefault( label, [ ] ).append( repr( use ) )
        # repr because the entries can contain values that Python cannot compare by size
        sorted_labels: List[ int ] = sorted( uses, key=lambda x: (get_bounds( start, x ) or (), sorted( uses[ x ] )) )
        number_of: Dict[ int, int ] = { x: i for i, x in enumerate( sorted_labels ) }

        # STEP 3: put it together, with numbers instead of labels
        # a wrong number cannot make different situations look equal, because all of the entries and bounds are compared
        def replace_labels( entries: List[ Tuple ] ) -> List[ Tuple ]:
            return [ (kind, tuple( number_of[ x ] for x in labels ), rest) for kind, labels, rest in entries ]

        return (
            tuple( sorted( replace_labels( node_entries ), key=repr ) ),
            tuple( replace_labels( fact_entries ) ),
            # bounds of every pair, since two time points can each be free but depend on each other
            tuple( get_bounds( x, y ) for i, x in enumerate( sorted_labels ) for y in sorted_labels[ i + 1: ] ),
        )

    # ******************************        Class Method Declaration        ****************************************** #
    # like select_next_open_node, but selects nothing if the same situation has already failed completely
    # parameters:
    #   _iter: iteration number, only used for printing
    #   state: how much of the value chronicle is in effect, and which time points are placed
    #   value_chronicle: facts and temporal network
    # returns: iterator of node ids, empty if the situation has failed before
    # assumptions: the iterator is used up only if everything that follows from each of its nodes has failed
    #   that is how _planning uses it: it goes on to the next node only after the last one has failed in every way
    #   the other assumptions are those of _describe_situation
    # limitations: keeps the description of every failed situation, so it needs memory for each of them
    def _select_unless_failed( self, _iter: int, state: ReferenceChronicle, value_chronicle: ValueChronicle
                               ) -> Iterator[ int ]:
        # this line runs when the first node is asked for, which is right after the iterator was made
        situation: Tuple = self._describe_situation( state )
        # the whole description is compared and not only its hash, so two different situations are never mixed up
        if situation in self.failed_situations:
            return
        yield from self.select_next_open_node( _iter, state, value_chronicle )
        # only reached once every node was tried and failed, a situation that led to the plan never gets here
        # if _repair_iteration rejects a plan it searches on, and a rejected plan counts as a failure as well
        # that is right, because _unsupported_ids only looks at facts and times, which are part of the description
        self.failed_situations.add( situation )

    # ******************************        Class Method Declaration        ****************************************** #
    # copy everything that a repair changes, so that the plan can be put back if the repair fails
    # backtracking cannot do this, because a repair also removes things from the middle of the plan
    # parameters: none
    # returns: attribute names with copies of their values, separately for the planner ("planner"), the value chronicle
    #   ("value_chronicle") and the temporal network ("temporal_network"), for _restore_plan
    # assumptions: the last call of plan() or plan_repair() found a temporal plan
    # limitations: generators cannot be copied, so the search that found the plan cannot be continued from the copy
    #   id_counter and the counts of iterations and expansions are left out, so node ids are never reused
    def _save_plan( self ) -> Dict[ str, Dict[ str, Any ] ]:
        value_chronicle: ValueChronicle = self.value_chronicle
        stn: TemporalNetwork = value_chronicle.temporal_network

        # the tree copies the dict of each node, but not the lists in it, and the search changes some of them in place
        sol_tree: DiGraph = self.sol_tree.copy()
        for node in sol_tree.nodes.values():
            for name, value in node.items():
                if name in { "next_node_id_iter", "selected_method_instances" }:
                    node[ name ] = None
                elif isinstance( value, list ):
                    node[ name ] = [ *value ]

        # assertions and their node ids are stored as one list for each predicate
        def copy_lists( lst_dict: Dict[ str, List ] ) -> Dict[ str, List ]:
            return { predicate: [ *lst ] for predicate, lst in lst_dict.items() }

        return {
            "planner": {
                "sol_tree": sol_tree,
                "state": self.state.copy(),
                "sol_plan": [ *self.sol_plan ],
                "schedule_dict": { **self.schedule_dict },
                "change_node_ids": copy_lists( self.change_node_ids ),
                "persistence_node_ids": copy_lists( self.persistence_node_ids ),
                "constraint_node_ids": [ *self.constraint_node_ids ],
                "node_id_visit_order": [ *self.node_id_visit_order ],
            },
            "value_chronicle": {
                "changes": copy_lists( value_chronicle.changes ),
                "persistences": copy_lists( value_chronicle.persistences ),
            },
            "temporal_network": {
                "min_stn": stn.min_stn.copy(),
                "constraint_lst": [ *stn.constraint_lst ],
                "last_time_point_label": stn.last_time_point_label,
            },
        }

    # ******************************        Class Method Declaration        ****************************************** #
    # put back a plan that was copied by _save_plan, in the same value chronicle object
    # parameters:
    #   saved_plan: result of _save_plan
    # returns: None
    # assumptions: saved_plan is from this planner, and plan() was not called since
    # limitations: a saved plan can only be restored once, because it is put back without copying it again
    #   the solution tree is a new object afterwards, so older references to it or its nodes are out of date
    def _restore_plan( self, saved_plan: Dict[ str, Dict[ str, Any ] ] ):
        for owner, part in (
                (self, "planner"),
                (self.value_chronicle, "value_chronicle"),
                (self.value_chronicle.temporal_network, "temporal_network"),
        ):
            for name, value in saved_plan[ part ].items():
                setattr( owner, name, value )

    # ******************************        Class Method Declaration        ****************************************** #
    # do one repair iteration: undo what is below the given nodes, keep all other choices, and search for new refinements
    # this is unrefineNodes and the call of the planner in the repair pseudocode (slide 15)
    # parameters:
    #   node_ids: ids of the nodes to unrefine, actions or goals
    # returns: True if a repair was found, the solution tree and the chronicle then contain it
    #   False if there is none that keeps all other choices, the kept choices are then lost as well
    # assumptions: _prepare_repair was called for the current plan, and no search was done since
    # limitations: does not restore anything after a failure, use _save_plan before and _restore_plan after it
    #   does not update schedule_dict and sol_plan for the repaired plan
    #   the search is not bounded, so it can take very long if there is no repair
    def _repair_iteration( self, node_ids: Set[ int ] ) -> bool:
        self._unrefine_nodes( node_ids )
        # every iteration keeps other choices, so start without the situations that failed in an earlier one
        self.failed_situations = set()
        self.iterations += self._planning( 0 )

        # the search only checks what it adds, so its result can take away the support of a kept choice
        # such a result is not a repair, reopen the last node as if it had failed and search for the next result
        # the root is closed (C) as long as the search has a result, and open (O) once every option has failed
        root = self.sol_tree.nodes[ 0 ]
        while root[ "status" ] == "C" and self._unsupported_ids():
            self._backtrack( closed_node_backtrack=True )
            self.iterations += self._planning( 0 )
        return root[ "status" ] == "C"

    # ******************************        Class Method Declaration        ****************************************** #
    # work out which nodes really have to be unrefined to unrefine the given ones
    # parameters:
    #   node_ids: ids of actions or goals
    # returns: ids of the nodes to unrefine, which differ from node_ids in three ways
    #   a node below another one is left out, because it is removed
    #   an action that should have started by now is replaced by its parent, because it cannot be done in the past
    #   a started action directly below the root is left out, because its method was undone in an earlier repair
    # assumptions: _prepare_repair was called for the current plan, so the last ordered time point is the current time
    # limitations: none
    def _nodes_to_unrefine( self, node_ids: Set[ int ] ) -> Set[ int ]:
        sol_tree: DiGraph = self.sol_tree
        nodes = sol_tree.nodes
        # scheduled time of every time point label in the old plan
        time_of: Dict[ int, int ] = self.schedule_dict
        current_time: int = time_of[ self.state.t_ordered[ -1 ] ]

        chosen_ids: Set[ int ] = set()
        for node_id in node_ids:
            parent_id: int = next( sol_tree.predecessors( node_id ) )
            is_action: bool = nodes[ node_id ][ "type" ] == "A"
            # an action is (name, labels, *args) and starts at its first label
            if is_action and time_of[ nodes[ node_id ][ "info" ][ 1 ][ 0 ] ] <= current_time:
                # too late to do this action differently, only the method that chose it can be replaced
                # directly below the root it is all that is left of its method, so there is nothing to undo
                if parent_id != 0:
                    chosen_ids.add( parent_id )
            else:
                # goals, and actions that are still to come, can be refined again themselves
                chosen_ids.add( node_id )

        # unrefining a node removes everything below it, so chosen nodes below another chosen one are not needed
        return chosen_ids - { y for x in chosen_ids for y in descendants( sol_tree, x ) }

    # ******************************        Class Method Declaration        ****************************************** #
    # do repair iterations until one finds a repair, moving up in the tree after each failure
    # this is the loop of the repair pseudocode (slide 15), with two differences: the broken nodes are unrefined before
    # moving up, and every combination of how far each of them moves up is tried instead of a single way up
    # example: a is below input goal A and b is below input goal B, and both a and b are broken
    #   0 levels up: { a, b }
    #   1 level up:  { A, b } and { a, B }, the one whose node moved up from an earlier time comes first
    #   2 levels up: { A, B }, reached from both sets before it but only tried once
    # parameters:
    #   broken_ids: ids of the broken nodes, from _prepare_repair
    # returns: True if a repair was found, the solution tree and the chronicle then contain it
    #   False if there is none for any combination, the plan is then as it was before the call
    # assumptions: _prepare_repair was called for the current plan, and no search was done since
    # limitations: input goals that are not above a broken node are never unrefined
    #   a search that does not end keeps all later combinations from being tried
    def _repair_loop( self, broken_ids: Set[ int ] ) -> bool:
        # start with the broken nodes themselves, as sorted tuples so that equal sets are also equal here
        first_ids: Tuple[ int, ... ] = tuple( sorted( self._nodes_to_unrefine( broken_ids ) ) )

        # sets of nodes that are still to be tried, as (levels moved up, time of the node that moved last, node ids)
        # heappop takes the smallest entry and compares from left to right, which gives the order of decision 17:
        # fewest levels first to keep as much of the old plan as possible, and the earliest node first among equals
        # node ids only decide if both are equal, nothing has moved yet in the first entry, so its time does not matter
        queue: List[ Tuple ] = [ (0, 0, first_ids) ]

        # every set that was ever put in the queue, because the same set can be reached in different orders
        # every iteration starts from the same plan, so trying exactly the same set again could only fail again
        added_sets: Set[ Tuple[ int, ... ] ] = { first_ids }

        while queue:
            level_count, _, node_ids = heappop( queue )

            # try this set, a failed iteration leaves the plan damaged, so copy it first and put it back afterwards
            saved_plan: Dict[ str, Dict[ str, Any ] ] = self._save_plan()
            if self._repair_iteration( { *node_ids } ):
                return True
            self._restore_plan( saved_plan )

            # the set failed, so add every set in which one of its nodes has moved up one level
            # restoring has replaced the tree, so its nodes have to be looked up again
            nodes = self.sol_tree.nodes
            for node_id in node_ids:
                parent_id: int = next( self.sol_tree.predecessors( node_id ) )
                # input goals are directly below the root and cannot move up
                if parent_id == 0:
                    continue

                # adding the parent is enough, _nodes_to_unrefine leaves out the node because it is below its parent
                # other nodes of the set below the same parent are left out too, so they move up together
                new_ids: Tuple[ int, ... ] = tuple( sorted( self._nodes_to_unrefine( { *node_ids, parent_id } ) ) )
                if new_ids in added_sets:
                    continue
                added_sets.add( new_ids )

                # the time of an action is its start, which is its first label: (name, labels, *args)
                # the time of a goal is when it has to hold: (label, *fact)
                info: Tuple = nodes[ node_id ][ "info" ]
                time_point: int = info[ 1 ][ 0 ] if nodes[ node_id ][ "type" ] == "A" else info[ 0 ]
                heappush( queue, (level_count + 1, self.schedule_dict[ time_point ], new_ids) )

        # every combination has failed, up to the input goals above the broken nodes
        return False

    # ******************************        Class Method Declaration        ****************************************** #
    # repair the last temporal plan after something unexpected was observed
    # undoes what is below the broken nodes, keeps all other choices, and searches for new decompositions
    # if that fails, it moves up in the tree and undoes more, see _repair_loop
    # parameters:
    #   current_time: time value at which repair starts, has to be later than t_min of the temporal network
    #   observation_lst: facts observed at current_time, as (predicate, *args, bool)
    # returns: the actions that have not started yet with their times, sorted by start, an empty list if nothing is left
    #   to do
    #   None if no plan repair exists within the classes of repair this function can produce, see
    #   .claude/repair_classes.md
    # assumptions: those of _prepare_repair
    # limitations: input goals that are not above a broken node are never undone
    #   if no repair is found, the old plan is restored without the observations, although it does not fit them
    #   the next call then has to include these observations again, if they still hold
    #   the search is not bounded, so a problem without a repair can take very long
    def plan_repair( self, current_time: int, observation_lst: List[ Tuple ] ) -> Optional[ List[ Tuple ] ]:
        if self.schedule_dict is None:
            raise ValueError( "There is no temporal plan to repair" )
        saved_plan: Dict[ str, Dict[ str, Any ] ] = self._save_plan()
        broken_ids: Set[ int ] = self._prepare_repair( current_time, observation_lst )
        nodes = self.sol_tree.nodes

        # remember what should have started by now, because the result only lists what is still to be done
        # broken actions among these need no special care, they are removed when their parent's method is undone
        started_ids: Set[ int ] = {
            x for x in nodes if nodes[ x ][ "type" ] == "A" and
            self.schedule_dict[ nodes[ x ][ "info" ][ 1 ][ 0 ] ] <= current_time
        }

        if broken_ids and not self._repair_loop( broken_ids ):
            # a failed repair leaves the old plan as it was, so the caller can try again with other observations
            self._restore_plan( saved_plan )
            return None

        # a failed repair iteration replaces the tree, so older references to it are out of date
        nodes = self.sol_tree.nodes
        # kept actions can run at other times than before, so all times are worked out again
        self.schedule_dict = self.value_chronicle.temporal_network.assign_values_to_time_points()
        # sol_plan keeps the labels, as after plan()
        self.sol_plan = [
            nodes[ x ][ "info" ] for x in nodes if nodes[ x ][ "type" ] == "A" and x not in started_ids
        ]
        # an action is (name, labels, *args), exchange its labels for their time values
        scheduled_plan: List[ Tuple ] = [
            (x[ 0 ], tuple( self.schedule_dict[ t ] for t in x[ 1 ] ), *x[ 2: ]) for x in self.sol_plan
        ]
        return sorted( scheduled_plan, key=lambda x: x[ 1 ] )

    # ******************************        Class Method Declaration        ****************************************** #
    # prepare the last temporal plan for repair after something unexpected was observed, changes the chronicle in place
    # only does the part that is needed once per repair, it does not repair the broken nodes
    # parameters:
    #   current_time: time at which repair starts, has to be later than t_min of the temporal network
    #   observation_lst: facts observed at current_time, as (predicate, *args, bool)
    # returns: ids of broken nodes, a node is broken if at least one of these is true
    #   1) one of its changes is contradicted by an observation
    #   2) one of its persistences is contradicted by an observation, or nothing makes it true anymore (unsupported)
    #   3) one of its temporal constraints cannot be satisfied, which is not possible yet (see assumptions)
    #   this includes started actions and goals that were already achieved
    # assumptions: the last call of plan() or plan_repair() found a temporal plan, and it ran as scheduled until
    #   current_time
    #   so every temporal constraint is still satisfied
    #   everything scheduled at current_time or earlier has happened unless an observation contradicts it, including the
    #   start of actions
    #   the first time point of an action is its start, and what an action needs is in its persistences
    # limitations: broken nodes still own what they added until now, _unrefine_nodes gives it to the root
    #   later persistences of a started action stay in the chronicle even if they are unsupported
    #   later time points are no longer ordered, but the constraints from their old order are still in effect
    #   nodes cannot be backtracked into afterwards, their saved states and restoration tuples no longer fit
    def _prepare_repair( self, current_time: int, observation_lst: List[ Tuple ] ) -> Set[ int ]:
        if self.schedule_dict is None:
            raise ValueError( "There is no temporal plan to repair" )
        sol_tree: DiGraph = self.sol_tree
        nodes = sol_tree.nodes
        state: ReferenceChronicle = self.state
        value_chronicle: ValueChronicle = self.value_chronicle
        stn: TemporalNetwork = value_chronicle.temporal_network
        time_of: Dict[ int, int ] = self.schedule_dict
        if not stn.t_min < current_time <= stn.t_max:
            raise ValueError( "Current time must be after t_min and no later than t_max" )
        if any( (*x[ :-1 ], not x[ -1 ]) in observation_lst for x in observation_lst ):
            raise ValueError( "Observations contradict each other" )

        # effects belong to their action and verified goals to their goal
        def responsible_id( node_id: int ) -> int:
            if nodes[ node_id ][ "type" ] in { "TSA", "VG" }:
                return next( sol_tree.predecessors( node_id ) )
            return node_id

        started_ids: Set[ int ] = {
            x for x in nodes if nodes[ x ][ "type" ] == "A" and time_of[ nodes[ x ][ "info" ][ 1 ][ 0 ] ] <= current_time
        }

        # persistences that are cut off end at t_before, observations are made at t_now
        t_before, t_now = stn.get_n_new_time_point_labels( 2 )
        time_of[ t_before ] = current_time - 1
        time_of[ t_now ] = current_time

        # assertions in effect with the node that added them, as (node id, assertion)
        changes: Dict[ str, List[ Tuple ] ] = {
            k: [ *zip( self.change_node_ids[ k ][ :n ], value_chronicle.changes[ k ][ :n ] ) ]
            for k, n in state.changes.items()
        }
        persistences: Dict[ str, List[ Tuple ] ] = {
            k: [ *zip( self.persistence_node_ids[ k ][ :n ], value_chronicle.persistences[ k ][ :n ] ) ]
            for k, n in state.persistences.items()
        }

        # an action cannot start now if something it needs right now is observed not to hold
        contradicted_facts: Set[ Tuple ] = { (*x[ :-1 ], not x[ -1 ]) for x in observation_lst }
        started_ids -= {
            node_id for persistence_lst in persistences.values() for node_id, persistence in persistence_lst
            if node_id in started_ids and time_of[ nodes[ node_id ][ "info" ][ 1 ][ 0 ] ] == current_time and
            time_of[ persistence[ 0 ] ] == current_time and persistence[ 2: ] in contradicted_facts
        }

        # a start time cannot tell a started action from one that should start now but cannot
        for node_id in nodes:
            if nodes[ node_id ][ "type" ] == "A":
                nodes[ node_id ][ "started" ] = node_id in started_ids

        # apply observations
        contradicted_ids: Set[ int ] = set()
        for observation in observation_lst:
            predicate: str = observation[ 0 ]
            fact: Tuple = observation[ :-1 ]
            observed: bool = observation[ -1 ]
            # the latest changes to this fact are what was expected to hold now
            known_change_lst: List[ Tuple ] = [
                x for x in changes[ predicate ] if x[ 1 ][ 1:-1 ] == fact and time_of[ x[ 1 ][ 0 ] ] <= current_time
            ]
            latest_time: int = max( (time_of[ x[ 1 ][ 0 ] ] for x in known_change_lst), default=stn.t_min )
            wrong_change_lst: List[ Tuple ] = [
                x for x in known_change_lst if time_of[ x[ 1 ][ 0 ] ] == latest_time and x[ 1 ][ -1 ] != observed
            ]
            wrong_persistence_lst: List[ Tuple ] = [
                x for x in persistences[ predicate ] if x[ 1 ][ 2:-1 ] == fact and x[ 1 ][ -1 ] != observed and
                time_of[ x[ 1 ][ 0 ] ] <= current_time <= time_of[ x[ 1 ][ 1 ] ]
            ]
            wrong_action_ids: Set[ int ] = {
                responsible_id( x[ 0 ] ) for x in wrong_change_lst + wrong_persistence_lst
            } & started_ids
            # a change expected now did not happen, one from an earlier time did and only stopped holding since then
            # an achieved goal is a persistence at its own time point
            contradicted_ids.update(
                    responsible_id( x[ 0 ] ) for x in wrong_change_lst if time_of[ x[ 1 ][ 0 ] ] == current_time
            )
            contradicted_ids.update( responsible_id( x[ 0 ] ) for x in wrong_persistence_lst )

            # replace what was expected now, and drop what the same actions would still do to the same fact
            # everything else those actions do is kept
            change_lst: List[ Tuple ] = [ ]
            for node_id, change in changes[ predicate ]:
                t: int = time_of[ change[ 0 ] ]
                is_wrong_now: bool = t == current_time and (node_id, change) in wrong_change_lst
                is_cancelled: bool = (change[ 1:-1 ] == fact and t > current_time and
                                      responsible_id( node_id ) in wrong_action_ids)
                if not is_wrong_now and not is_cancelled:
                    change_lst.append( (node_id, change) )
            changes[ predicate ] = [ *change_lst, (0, (t_now, *observation)) ]
            persistence_lst: List[ Tuple ] = [ ]
            for node_id, persistence in persistences[ predicate ]:
                t: int = time_of[ persistence[ 0 ] ]
                if (node_id, persistence) in wrong_persistence_lst:
                    # it did hold until now
                    if t < current_time:
                        persistence_lst.append( (node_id, (persistence[ 0 ], t_before, *persistence[ 2: ])) )
                elif (persistence[ 2:-1 ] != fact or t <= current_time or
                      responsible_id( node_id ) not in wrong_action_ids):
                    persistence_lst.append( (node_id, persistence) )
            persistences[ predicate ] = persistence_lst

        # find unsupported persistences, as (start time, responsible node id, (predicate, *args, bool))
        # input facts belong to the root, which cannot be broken
        needed_lst: List[ Tuple ] = sorted(
                (
                    (time_of[ x[ 0 ] ], responsible_id( node_id ), x[ 2: ])
                    for persistence_lst in persistences.values() for node_id, x in persistence_lst
                    if time_of[ x[ 0 ] ] > current_time and node_id != 0
                ),
                key=lambda x: x[ 0 ],
        )
        broken_ids: Set[ int ] = contradicted_ids - { 0 }

        # started actions still have their effects, other broken nodes do nothing after now
        def will_not_happen( time_point: int, node_id: int ) -> bool:
            responsible: int = responsible_id( node_id )
            if responsible not in broken_ids - started_ids:
                return False
            # an action that should start now but cannot leaves nothing behind, not even what it needed now
            return time_of[ time_point ] > current_time or (
                    nodes[ responsible ][ "type" ] == "A" and time_of[ time_point ] == current_time)

        # go from earliest to latest, because a broken node can take away what later ones need
        # repeat until nothing changes, because a node can also break after it has already supported something
        previous_count: int = -1
        while len( broken_ids ) != previous_count:
            previous_count = len( broken_ids )
            for t, needed_by_id, needed in needed_lst:
                if needed_by_id in broken_ids:
                    continue
                earlier_change_lst: List[ Tuple ] = [
                    change for node_id, change in changes[ needed[ 0 ] ]
                    if change[ 1:-1 ] == needed[ :-1 ] and time_of[ change[ 0 ] ] <= t and
                    not will_not_happen( change[ 0 ], node_id )
                ]
                # the latest change decides, a fact that was never changed is False
                latest_change: Tuple = max( earlier_change_lst, key=lambda x: time_of[ x[ 0 ] ], default=(False,) )
                if latest_change[ -1 ] != needed[ -1 ]:
                    broken_ids.add( needed_by_id )
        for assertions in (changes, persistences):
            for predicate, assertion_lst in assertions.items():
                assertions[ predicate ] = [ x for x in assertion_lst if not will_not_happen( x[ 1 ][ 0 ], x[ 0 ] ) ]

        # every assertion stays with the node that added it, so a later repair still knows what caused it
        for predicate, change_lst in changes.items():
            value_chronicle.changes[ predicate ][ : ] = [ x[ 1 ] for x in change_lst ]
            self.change_node_ids[ predicate ] = [ x[ 0 ] for x in change_lst ]
            state.changes[ predicate ] = len( change_lst )
        for predicate, persistence_lst in persistences.items():
            value_chronicle.persistences[ predicate ][ : ] = [ x[ 1 ] for x in persistence_lst ]
            self.persistence_node_ids[ predicate ] = [ x[ 0 ] for x in persistence_lst ]
            state.persistences[ predicate ] = len( persistence_lst )

        # past and current time points have fixed times, the others cannot be earlier than now
        temporal_constraint_lst: List[ TemporalConstraint ] = [
            (x, "==", 0, t - stn.t_min) for x, t in time_of.items() if x != 0 and t <= current_time
        ] + [
            (t_now, "<=", x, 0) for x, t in time_of.items() if t > current_time
        ]
        success_flag: bool = stn.add_temporal_constraints_from( temporal_constraint_lst )[ 0 ]
        assert success_flag, "the schedule does not satisfy the temporal network"
        self.constraint_node_ids += [ 0 ] * len( temporal_constraint_lst )
        state.temporal_constraints = len( stn.constraint_lst )

        # planning continues from the last ordered time point, so the order has to end now
        # later time points have to be placed again, new ones may come before them
        # after an earlier repair that found nothing broken, later time points have not been placed in the order again
        time_point_lst: List[ int ] = sorted( [ *state.t_ordered, *state.t_unordered ], key=lambda x: time_of[ x ] )
        past_lst: List[ int ] = [ x for x in time_point_lst if time_of[ x ] < current_time ]
        current_lst: List[ int ] = [ x for x in time_point_lst if time_of[ x ] == current_time ]
        state.t_unordered = [ x for x in time_point_lst if time_of[ x ] > current_time ]
        state.t_ordered = [ *past_lst, t_before, *current_lst, t_now ]
        self._add_nodes_and_edges( 0, [ ("TOC", t_before), ("TOC", t_now) ] )
        # time points of protected facts have to stay when the node that introduced them is removed
        protected_time_points: Set[ int ] = { x for x, t in time_of.items() if t <= current_time }
        for node_id in started_ids:
            protected_time_points.update( nodes[ node_id ][ "info" ][ 1 ] )
        for node_id in [ *nodes ]:
            node = nodes[ node_id ]
            if node[ "type" ] != "TOC":
                continue
            time_point: int = node[ "info" ][ 1 ]
            if time_point in protected_time_points:
                sol_tree.remove_edge( next( sol_tree.predecessors( node_id ) ), node_id )
                sol_tree.add_edge( 0, node_id )
                node[ "depth" ] = 1
            if time_of[ time_point ] <= current_time:
                node[ "status" ] = "C"
            else:
                # reopen as if it was never placed
                node.update(
                        status="O", state=None, next_node_id_iter=None, next_node_id=None,
                        temporal_restoration_tuple=None,
                        seperation_condition_lst=[ *default_separation_condition_tup ],
                )

        return broken_ids

    # ******************************        Class Method Declaration        ****************************************** #
    # remove everything below the given nodes and what they added to the chronicle, and open them for planning again
    # two things stay, because they cannot be undone: started actions with all they added move directly below the root,
    # and what the removed nodes added and has already happened goes to the root
    # this is removeDescendants and unrefineNodes of the repair pseudocode (slide 15), the planner is not called
    # parameters:
    #   node_ids: ids of the nodes to unrefine, actions or goals
    # returns: ids of the nodes that were unrefined, see _nodes_to_unrefine for how they differ from node_ids
    # assumptions: _prepare_repair was called for the current plan, so started actions are marked and time points through
    #   now are below the root
    # limitations: a time point that a removed node introduced stays if a kept assertion uses it, but without the
    #   constraints of the removed node, so only its place in the old order is left
    #   does not check whether what is kept is still supported, the new decompositions may support it again
    #   the order of later time points used by kept nodes stays, so some repairs are only possible higher up in the tree
    #   cannot be undone
    def _unrefine_nodes( self, node_ids: Set[ int ] ) -> Set[ int ]:
        sol_tree: DiGraph = self.sol_tree
        nodes = sol_tree.nodes
        state: ReferenceChronicle = self.state
        # scheduled time of every time point label in the old plan
        time_of: Dict[ int, int ] = self.schedule_dict
        current_time: int = time_of[ state.t_ordered[ -1 ] ]

        chosen_ids: Set[ int ] = self._nodes_to_unrefine( node_ids )
        below_ids: Set[ int ] = { y for x in chosen_ids for y in descendants( sol_tree, x ) }
        # what has started cannot be undone, so it stays with everything it added
        for node_id in [ x for x in below_ids if nodes[ x ].get( "started", False ) ]:
            sol_tree.remove_edge( next( sol_tree.predecessors( node_id ) ), node_id )
            sol_tree.add_edge( 0, node_id )
            nodes[ node_id ][ "depth" ] = 1
            effect_ids: Set[ int ] = descendants( sol_tree, node_id )
            for effect_id in effect_ids:
                nodes[ effect_id ][ "depth" ] = 2
            below_ids -= { node_id } | effect_ids
        removed_owner_ids: Set[ int ] = chosen_ids | below_ids
        removed_time_points: Set[ int ] = {
            nodes[ x ][ "info" ][ 1 ] for x in below_ids if nodes[ x ][ "type" ] == "TOC"
        }

        # remove assertions, and collect the time points that the remaining ones use
        value_chronicle: ValueChronicle = self.value_chronicle
        used_time_points: Set[ int ] = set()
        # a change has one time point, a persistence has a start and an end
        for assertions, owner_ids, counts, time_point_count in (
                (value_chronicle.changes, self.change_node_ids, state.changes, 1),
                (value_chronicle.persistences, self.persistence_node_ids, state.persistences, 2),
        ):
            for predicate, assertion_lst in assertions.items():
                kept_lst: List[ Tuple ] = [ ]
                for node_id, assertion in zip( owner_ids[ predicate ], assertion_lst ):
                    if node_id in removed_owner_ids:
                        if time_of[ assertion[ 0 ] ] > current_time:
                            continue
                        # the past cannot be changed, but only the part of a persistence that has happened is protected
                        if time_of[ assertion[ time_point_count - 1 ] ] > current_time:
                            assertion = (assertion[ 0 ], state.t_ordered[ -1 ], *assertion[ 2: ])
                        node_id = 0
                    kept_lst.append( (node_id, assertion) )
                owner_ids[ predicate ] = [ x[ 0 ] for x in kept_lst ]
                assertion_lst[ : ] = [ x[ 1 ] for x in kept_lst ]
                counts[ predicate ] = len( kept_lst )
                used_time_points.update( t for _, x in kept_lst for t in x[ :time_point_count ] )

        # a kept action can start at a time point that a removed node introduced, so that time point has to stay
        for node_id in [ *below_ids ]:
            if nodes[ node_id ][ "type" ] == "TOC" and nodes[ node_id ][ "info" ][ 1 ] in used_time_points:
                sol_tree.remove_edge( next( sol_tree.predecessors( node_id ) ), node_id )
                sol_tree.add_edge( 0, node_id )
                nodes[ node_id ][ "depth" ] = 1
                below_ids.remove( node_id )
        removed_time_points -= used_time_points

        # remove constraints, any that mentions a removed time point would keep it in the network
        # the old order of later time points goes as well, the part that is still needed is added again below
        stn: TemporalNetwork = value_chronicle.temporal_network
        later_toc_ids: Dict[ int, int ] = {
            nodes[ x ][ "info" ][ 1 ]: x for x in nodes
            if nodes[ x ][ "type" ] == "TOC" and nodes[ x ][ "status" ] == "O" and x not in below_ids
        }
        removed_owner_ids |= set( later_toc_ids.values() )
        removed_indices: Set[ int ] = {
            i for i, (node_id, x) in enumerate( zip( self.constraint_node_ids, stn.constraint_lst ) )
            if node_id in removed_owner_ids or x[ 0 ] in removed_time_points or x[ 2 ] in removed_time_points
        }
        self.constraint_node_ids = [ x for i, x in enumerate( self.constraint_node_ids ) if i not in removed_indices ]
        stn.remove_temporal_constraints( removed_indices )

        # kept nodes may rely on the order of the time points they use without having added a constraint for it
        # constraints of the root do not count, otherwise a deadline would tie its goal to the old order
        # those of started actions do not either, their effects happen at fixed times
        for node_id, constraint in zip( self.constraint_node_ids, stn.constraint_lst ):
            if node_id != 0 and nodes[ node_id ][ "type" ] != "TOC" and not nodes[ node_id ].get( "started", False ):
                used_time_points.update( (constraint[ 0 ], constraint[ 2 ]) )
        later_lst: List[ int ] = sorted( used_time_points & later_toc_ids.keys(), key=lambda x: time_of[ x ] )
        order_constraint_lst: List[ TemporalConstraint ] = [
            (x, "==" if time_of[ x ] == time_of[ y ] else "<", y, 0)
            for x, y in zip( [ state.t_ordered[ -1 ], *later_lst ], later_lst )
        ]
        success_flag: bool = stn.add_temporal_constraints_from( order_constraint_lst )[ 0 ]
        assert success_flag, "the old order does not satisfy the temporal network"
        self.constraint_node_ids += [ later_toc_ids[ x ] for x in later_lst ]
        state.temporal_constraints = len( stn.constraint_lst )

        # remove the old decompositions, which are all nodes below the chosen ones, and their time points
        sol_tree.remove_nodes_from( below_ids )
        state.t_unordered = [ x for x in state.t_unordered if x not in removed_time_points ]
        for time_point in removed_time_points:
            del time_of[ time_point ]

        # the chosen nodes themselves stay, open them so that the planner can decompose them again
        # their constraints were removed above, undoing them again with the old restoration tuple would damage the network
        for node_id in chosen_ids:
            node = nodes[ node_id ]
            node.update(
                    status="O", state=None, next_node_id_iter=None, next_node_id=None, temporal_restoration_tuple=None,
            )
            if node[ "type" ] == "G":
                node.update(
                        selected_method=None, available_methods=[ *node[ "methods" ] ], selected_method_instances=None,
                        exhausted_methods=False,
                )
            else:
                node[ "temporal_singleton_action_lst" ] = None

        # start from the root as plan() does, so nodes from before the repair cannot be backtracked into
        self.node_id_visit_order = [ 0 ]
        nodes[ 0 ].update( next_node_id_iter=None, next_node_id=None, state=state.copy() )

        return chosen_ids

    # ******************************        Class Method Declaration        ****************************************** #
    # find nodes with a persistence that nothing makes true, at the earliest times the temporal network allows
    # example: a kept move needs the agent at 1 when it starts, but the new part of the plan has moved the agent to 0
    # parameters: none
    # returns: ids of the nodes that added such a persistence, empty if everything is supported
    # assumptions: planning succeeded, so every time point label is linked to the first one
    #   changes at the same time do not contradict each other, and a fact that was never changed is False
    # limitations: persistences of the root and of started actions are not checked, they are input, have already
    #   happened, or belong to something that can no longer be stopped
    #   does not check that a fact stays true until the persistence ends, the chronicle checks do that
    def _unsupported_ids( self ) -> Set[ int ]:
        state: ReferenceChronicle = self.state
        value_chronicle: ValueChronicle = self.value_chronicle
        # labels alone do not tell what comes first, so compare the time values they are scheduled at
        time_of: Dict[ int, int ] = value_chronicle.temporal_network.assign_values_to_time_points()
        unsupported_ids: Set[ int ] = set()

        # a persistence can only be supported by changes to the same predicate, so look at one predicate at a time
        for predicate, count in state.persistences.items():
            # the lists can still contain entries from backtracking, only the first ones are in effect
            change_lst: List[ Tuple ] = value_chronicle.changes[ predicate ][ :state.changes[ predicate ] ]
            persistence_lst: List[ Tuple ] = value_chronicle.persistences[ predicate ][ :count ]
            # runs parallel to persistence_lst, the id at an index is the node that added the persistence there
            owner_ids: List[ int ] = self.persistence_node_ids[ predicate ][ :count ]

            for node_id, persistence in zip( owner_ids, persistence_lst ):
                # the root (0) owns input facts and the past, which cannot lose their support
                # started actions can no longer be stopped, so nothing could be done about them
                if node_id == 0 or self.sol_tree.nodes[ node_id ].get( "started", False ):
                    continue

                # a persistence is (start label, end label, predicate, *args, bool)
                start: int = time_of[ persistence[ 0 ] ]
                fact: Tuple = persistence[ 2:-1 ]
                needed_value: bool = persistence[ -1 ]

                # a change is (label, predicate, *args, bool)
                # keep changes to exactly this fact that happen by the time it is needed
                earlier_change_lst: List[ Tuple ] = [
                    x for x in change_lst if x[ 1:-1 ] == fact and time_of[ x[ 0 ] ] <= start
                ]

                # a later change replaces the value of an earlier one, so only the latest decides
                # without any change the fact has its default value, which is False
                latest_change: Tuple = max( earlier_change_lst, key=lambda x: time_of[ x[ 0 ] ], default=(False,) )
                if latest_change[ -1 ] != needed_value:
                    unsupported_ids.add( node_id )

        return unsupported_ids

    # ******************************        Class Method Declaration        ****************************************** #
    # search until every node is refined, or until everything was tried and failed
    # parameters:
    #   root_node_id: id of the root of the solution tree
    # returns: number of iterations, the result is in the solution tree: the root is closed (C) if there is a plan, and
    #   open (O) if there is none
    # assumptions: the solution tree, self.state and node_id_visit_order belong together, as plan(), _unrefine_nodes and
    #   _backtrack leave them
    # limitations: the search is not bounded, so it can take very long
    #   temporal planning only skips failed situations without a depth limit, cycle check and blacklist
    def _planning(self, root_node_id):
        is_temporal = self.is_temporal
        value_chronicle = self.value_chronicle
        select_next_open_node = self.select_next_open_node
        sol_tree = self.sol_tree
        node_id_visit_order = self.node_id_visit_order
        backtrack = self._backtrack
        node_refine = self._node_refine
        add_nodes_and_edges = self._add_nodes_and_edges
        goals_not_achieved = self._goals_not_achieved
        _iter = 0
        # prev_node is the node id that was last closed
        # for initial planning the root node id is used and considered closed
        verbose = self._verbose
        need_new_curr_node = False
        # a depth limit, the cycle check and the blacklist make failure depend on something that is not in the description
        # of a situation: the depth of a node, the states before it, and the numbers used as labels
        if (is_temporal and self.skip_failed_situations and self.max_depth is None and
                not self.branch_cycle_check_flag and not self.blacklist):
            select_next_open_node = self._select_unless_failed
        while True:
            _iter += 1
            # assert _iter < 1000
            # if every node in tree is closed, then planning has completed successfully
            if (sol_tree.nodes[ root_node_id ][ 'status' ] == 'O' or all(
                    [ sol_tree.nodes[ node_id ][ 'status' ] == 'C' for node_id in
                        dfs_preorder_nodes( sol_tree, root_node_id ) ],
            )):
                return _iter
            print(
                    all(
                            [ sol_tree.nodes[ node_id ][ 'status' ] == 'C' for node_id in
                                dfs_preorder_nodes( sol_tree, root_node_id ) ],
                    ),
            )


            prev_node_id = -1
            # curr_node_id = -1
            # print( node_id_visit_order )
            # print( "CLOSED NODES" )
            # print(
            #         [ sol_tree.nodes[ x ][ "info" ] for x in
            #             filter( lambda y: sol_tree.nodes[ y ][ "status" ] == "C", sol_tree.nodes ) ],
            # )
            # print( "OPEN NODES" )
            # print(
            #         [ sol_tree.nodes[ x ][ "info" ] for x in
            #             filter( lambda y: sol_tree.nodes[ y ][ "status" ] == "O", sol_tree.nodes ) ],
            # )


            # print( "OPEN NODES" )
            # for node_id in dfs_preorder_nodes( sol_tree, root_node_id ):
            #     if sol_tree.nodes[ node_id ][ 'status' ] == 'O':
            #         print( sol_tree.nodes[ node_id ][ "info" ] )
            # increment iteration count

            # get previous node from node_id_visit_order
            # curr_node will be gotten from prev_node
            prev_node_id = node_id_visit_order[ -1 ]
            # print( prev_node_id )
            prev_node = sol_tree.nodes[ prev_node_id ]
            # if prev_node does not have an iterator to find current node, instantiate one
            # having the iterator on the node allows for us to avoid nodes we checked already


            if prev_node[ "next_node_id_iter" ] is None:
                if verbose > 2:
                    print(
                            "Iteration " + str( _iter ) + " " +
                            "Node " + str( prev_node_id ) + "; " + str(
                                    prev_node[ "info" ],
                            ) + "; has no next_node_id_iter, instantiating",
                    )
                prev_node[ "next_node_id_iter" ] = select_next_open_node(
                        _iter, self.state.copy(), value_chronicle,
                )
                assert (prev_node[ "next_node_id_iter" ] is not None)
                need_new_curr_node = True
            # check for cases where new current node is needed
            # prev_node is freshly closed, iterator used first time
            if prev_node[ "next_node_id" ] is None:
                if verbose > 2:
                    print(
                            "Node " + str( prev_node_id ) + ": " + str(
                                    prev_node[ "info" ],
                            ) + ", has no next_node_id, preparing to select",
                    )
                    # print( "next_node_id was None" )
                need_new_curr_node = True
            # some current nodes (as of now goals and tasks) will need multiple iterations to
            # exhaust all potential methods, here we check if a new current node should be set
            # or to use the old (same as previous iteration) current node again
            else:
                curr_node_id = cast( int, prev_node[ "next_node_id" ] )
                curr_node = sol_tree.nodes[ curr_node_id ]
                # check if goal or task
                if curr_node[ "type" ] in { "G", "T", "M" }:
                    # check if methods have been exhausted
                    if curr_node[ "exhausted_methods" ]:
                        need_new_curr_node = True
                        if verbose > 2:
                            print(
                                    "Node " + str( curr_node_id ) + ", " + str(
                                            curr_node[ "info" ],
                                    ) + ", has exhausted methods for present current node",
                            )
                            # print( "curr_node was " + str( curr_node_id ) )
                    else:
                        need_new_curr_node = False
                # time points may have another separation condition left to try
                elif curr_node[ "type" ] == "TOC" and curr_node[ "seperation_condition_lst" ] != [ ]:
                    need_new_curr_node = False
                else:
                    if curr_node[ "type" ] == "TOC":
                        # both separations tried here, later visits must be able to try both again
                        curr_node[ "seperation_condition_lst" ] = [ *default_separation_condition_tup ]
                    need_new_curr_node = True
                    # print( "type was not in {G,T,M}" )
                    # print( "curr_node was " + str( curr_node_id ) )
                    # print( "curr_node_type was " + str( curr_node[ "type" ] ) )

            # set current node for this iteration, need_new_curr_node pull from iterator
            # if the iterator has been exhausted, we will need to reopen the previous node and set as current node,
            # pop the previous node off of node_id_vist_order, set the
            # previous node to the last id in the node_id_visit_order, and return to top of loop
            if need_new_curr_node:
                try:
                    curr_node_id = next( prev_node[ "next_node_id_iter" ] )
                    prev_node[ "next_node_id" ] = curr_node_id
                    need_new_curr_node = False
                except StopIteration:

                    if verbose > 2:
                        print(
                                "Node " + str(
                                        prev_node_id,
                                ) + ", " + str(
                                        prev_node[ "info" ],
                                ) + ", has exhausted its next_node_id_iter, backtracking",
                        )
                    # print( prev_node )
                    backtrack( closed_node_backtrack=True )
                    # return to loop start
                    # I do not understand why this breaks the temporal mode and is needed for atemporal
                    # loop back to start for root to terminate planning as impossible
                    # if not is_temporal:
                    continue
            else:
                curr_node_id = cast( int, prev_node[ "next_node_id" ] )

            node_refine( curr_node_id, _iter, value_chronicle=value_chronicle, verbose=verbose )


    # ******************************        Class Method Declaration        ****************************************** #
    # record which node added the newest changes, persistences and temporal constraints
    # parameters:
    #   node_id: id of the node that was just refined successfully
    #   old_reference: reference chronicle before the node was refined
    #   new_reference: reference chronicle after the node was refined
    # returns: None
    # assumptions: refining a node only adds entries to the end of the chronicle lists
    # limitations: none
    def _record_node_ids( self, node_id: int, old_reference: ReferenceChronicle, new_reference: ReferenceChronicle ):
        for node_ids, old_lengths, new_lengths in (
                (self.change_node_ids, old_reference.changes, new_reference.changes),
                (self.persistence_node_ids, old_reference.persistences, new_reference.persistences),
        ):
            for predicate, new_length in new_lengths.items():
                old_length: int = old_lengths[ predicate ]
                if new_length > old_length:
                    # also drops ids left over from backtracking
                    node_ids[ predicate ][ old_length: ] = [ node_id ] * (new_length - old_length)
        old_count: int = old_reference.temporal_constraints
        self.constraint_node_ids[ old_count: ] = [ node_id ] * (new_reference.temporal_constraints - old_count)

    # ******************************        Class Method Declaration        ****************************************** #
    # try to refine one node, on success close it and add its children, otherwise backtrack
    # parameters:
    #   curr_node_id: id of the node to refine
    #   _iter: iteration number, only used for printing
    #   verbose: verbosity from 0 to 3, None to use the planner's default
    #   value_chronicle: facts and temporal network for temporal planning, None for atemporal planning
    # returns: None, the result is in the solution tree, self.state and value_chronicle
    # assumptions: curr_node_id was selected by the last node in node_id_visit_order
    # limitations: tries one refinement per call, some debug output is printed even if verbose is 0
    def _node_refine(
            self, curr_node_id: int, _iter: int, verbose: Optional[ int ] = None,
        value_chronicle: Optional[ValueChronicle]=None ):
        node_id_visit_order = self.node_id_visit_order
        sol_tree = self.sol_tree
        is_temporal = self.is_temporal
        backtrack = self._backtrack
        if verbose is None:
            verbose = self._verbose
        self.node_expansions += 1
        curr_node = self.sol_tree.nodes[curr_node_id]
        # If curr_node already has a value for state, it means that the algorithm backtracked to this node.
        # if is_temporal:
        #     print( curr_node[ "info" ] )
        #     print( 'CURR NODE REFINE START STATE' )
        #     print( self.state.t_ordered )
        #     print( self.state.t_unordered )
        if curr_node_id in node_id_visit_order:
            # Modify the current state as the saved state at that node.
            self.state = curr_node[ 'state' ].copy()
        # If curr_node doesn't have value for state, it means that the node is visited for the first time.
        else:
            # Save the current state in the node.
            curr_node[ 'state' ] = self.state.copy()
        curr_node_info = curr_node[ 'info' ]
        if is_temporal:
            print( 'CURR STATE BEFORE REFINE' )
            print( [ *value_chronicle.temporal_network.min_stn.edges.data() ] )
            print( self.state.t_ordered )
            print( self.state.t_unordered )
            for k in value_chronicle.changes.keys():
                # print( value_chronicle.changes[ k ] )
                # print( self.state.changes[ k ] )
                print( value_chronicle.changes[ k ][ :self.state.changes[ k ] + 1 ] )

            for k in value_chronicle.persistences.keys():
                # print( value_chronicle.persistences[ k ] )
                # print( self.state.persistences[ k ] )
                print( value_chronicle.persistences[ k ][ :self.state.persistences[ k ] + 1 ] )

            print( "VISIT ORDER" )
            print( [ sol_tree.nodes[ x ][ "info" ] for x in node_id_visit_order ] )
            print( "OPEN NODES" )
            print(
                    [ sol_tree.nodes[ x ][ "info" ] for x in
                        filter( lambda y: sol_tree.nodes[ y ][ "status" ] == "O", sol_tree.nodes ) ],
            )
            # print( "CURRENT GOAL NETWORK" )
            # print( [ sol_tree.nodes[ x ][ "info" ] for x in sol_tree.nodes ] )
            if is_temporal:
                toc_closed_node_id_lst = [
                    *filter(
                            lambda x: sol_tree.nodes[ x ][ "type" ] == "TOC" and sol_tree.nodes[ x ][ "status" ] == "C",
                            sol_tree.nodes,
                    ),
                ]
                toc_closed_node_lst = [
                    *map(
                            lambda x: sol_tree.nodes[ x ][ "info" ][ 1 ], toc_closed_node_id_lst,
                    ),
                ]
                toc_open_node_id_lst = [
                    *filter(
                            lambda x: sol_tree.nodes[ x ][ "type" ] == "TOC" and sol_tree.nodes[ x ][ "status" ] == "O",
                            sol_tree.nodes,
                    ),
                ]
                toc_open_node_lst = [
                    *map(
                            lambda x: sol_tree.nodes[ x ][ "info" ][ 1 ], toc_open_node_id_lst,
                    ),
                ]
                # print( "CLOSED TIME POINTS" )
                # print( toc_closed_node_lst )
                print( "ORDERED TIME POINTS" )
                print( self.state.t_ordered )
                # print( sol_tree.nodes[ node_id_visit_order[ -1 ] ][ "state" ].t_ordered )
                assert self.state.t_ordered == curr_node[ "state" ].t_ordered
                # print( "OPEN TIME POINTS" )
                # print( toc_open_node_lst )
                print( "UNORDERED TIME POINTS" )
                print( self.state.t_unordered )
                # print( sol_tree.nodes[ node_id_visit_order[ -1 ] ][ "state" ].t_unordered )
                assert self.state.t_unordered == curr_node[ "state" ].t_unordered
                # print( "CLOSED TIME POINTS NOT IN VISITED NODES" )
                # toc_closed_id_node_tup_lst = zip( toc_closed_node_id_lst, toc_closed_node_lst )
                # toc_closed_unvisited_lst = [ ]
                # for node_id, time_point in toc_closed_id_node_tup_lst:
                #     if node_id not in node_id_visit_order:
                #         toc_closed_unvisited_lst.append( time_point )
                # print( toc_closed_unvisited_lst )
                # print( "  IN NETWORK" )
                # print( [ *value_chronicle.temporal_network.min_stn.nodes ] )
                # print( [ *value_chronicle.temporal_network.min_stn.edges.data() ] )
                assert set( self.state.t_unordered ) | set( self.state.t_ordered ) == set(
                        value_chronicle.temporal_network.min_stn.nodes,
                )
                assert set( toc_open_node_lst ) == set( self.state.t_unordered )
                assert set( toc_closed_node_lst ) == set( self.state.t_ordered )
                assert set( toc_closed_node_lst ) & set( toc_open_node_lst ) == set()
                assert len( set( toc_closed_node_lst ) ) == len( toc_closed_node_lst )
                assert len( set( toc_open_node_lst ) ) == len( toc_open_node_lst )

        # If current node is a Task
        if curr_node['type'] == 'T':

            subtasks = None
            # consider failure if next decomposition would exceed max depth
            if self.max_depth is None or curr_node["depth"] < self.max_depth:
                # If methods are available for refining the task, use them.
                while curr_node[ 'available_methods' ] != [ ]:
                    # get method instance
                    if curr_node[ 'selected_method_instances' ] is None:
                        method = curr_node[ 'available_methods' ][ 0 ]
                        curr_node[ 'selected_method' ] = method
                        # create method instance generator
                        curr_node[ 'selected_method_instances' ] = method( self.state.copy(), *curr_node_info[ 1: ] )
                    try:
                        subtasks = next( curr_node[ 'selected_method_instances' ] )
                    # exhausted all instances of selected method select new method
                    except StopIteration:
                        # get next method
                        curr_node[ 'available_methods' ].pop( 0 )
                        if len( curr_node[ 'available_methods' ] ) > 0:
                            method = curr_node[ 'available_methods' ][ 0 ]
                            curr_node[ 'selected_method' ] = method
                            # create method instance generator
                            curr_node[ 'selected_method_instances' ] = method(
                                    self.state.copy(), *curr_node_info[ 1: ],
                            )
                    if subtasks is not None:
                        curr_node[ 'status' ] = 'C'
                        # if curr_node_id not in node_id_visit_order:
                        node_id_visit_order.append( curr_node_id )
                        _id = self._add_nodes_and_edges( curr_node_id, subtasks )

                        if verbose > 2:
                            print(
                                    'Iteration {}, Task {} successfully refined\n Subtasks: {}'.format(
                                            _iter,
                                            repr( curr_node_info ),
                                            str( subtasks ),
                                    ),
                            )
                        break
            if subtasks is None:
                if verbose > 2:
                    print('Iteration {}, Task {} refinement failed'.format(_iter, repr(curr_node_info)))
                    print('Iteration {}, Backtracking to {}.'.format(
                        _iter, repr(self.sol_tree.nodes[curr_node_id]['info'])))
                curr_node[ 'exhausted_methods' ] = True
                backtrack()

                # curr_node[ 'available_methods' ] = iter( curr_node[ 'methods' ] )

        # If current node is an Action
        elif curr_node['type'] == 'A':
            new_state = None
            # If the Action is not blacklisted
            if curr_node_info not in self.blacklist:
                # handle temporal actions having RestorationTuple Output
                if is_temporal:
                    # print( "TEMPORAL ACTION" )
                    # print( curr_node_info )
                    # print( self.state )
                    # print( value_chronicle.changes )
                    temporal_action_output: TemporalActionOutput = curr_node[ 'action' ](
                            self.state.copy(), value_chronicle, *curr_node_info[ 1: ],
                    )
                    if temporal_action_output is not None:
                        restoration_tup: RestorationTuple = temporal_action_output[ 0 ]
                        temporal_singleton_action_lst: List[ TemporalSingletonAction ] = temporal_action_output[
                            1 ]
                        # this will handle object change and persistence rollback
                        new_state: ReferenceChronicle = restoration_tup[ 0 ]
                        temporal_restoration_tup: TemporalRestorationTuple = restoration_tup[ 1 ]
                        # these will handle temporal network rollback
                        curr_node[ "temporal_restoration_tuple" ] = temporal_restoration_tup
                        curr_node[ "temporal_singleton_action_lst" ] = temporal_singleton_action_lst
                        # adds a temporal order choice node for every new time point label
                        time_point_add_lst: List[ int ] = temporal_restoration_tup[ 0 ]
                        # make sure all time points have
                        for tsa in temporal_singleton_action_lst:
                            if all(
                                    [
                                        tsa[ 1 ] not in time_point_add_lst,
                                        tsa[ 1 ] not in self.state.t_ordered,
                                        tsa[ 1 ] not in self.state.t_unordered,
                                    ],
                            ):
                                time_point_add_lst.append( tsa[ 1 ] )
                        toc_lst: List[ TOCSpecTuple ] = [ ("TOC", x) for x in time_point_add_lst ]
                        # update unordered
                        new_state.t_unordered += time_point_add_lst
                        # adds TSA and TOC nodes as children
                        self._add_nodes_and_edges( curr_node_id, temporal_singleton_action_lst + toc_lst )
                    else:
                        new_state = None
                else:
                    new_state = curr_node['action'](self.state.copy(), *curr_node_info[1:])
                if new_state is None or self.branch_cyclic( new_state, curr_node_id ):
                    new_state = None
                # If Action was successful, update the state.
                if new_state is not None:
                    curr_node['status'] = 'C'
                    # if curr_node_id not in node_id_visit_order:
                    node_id_visit_order.append( curr_node_id )
                    self.state = new_state.copy()
                    if verbose > 2:
                        print('Iteration {}, Action {} successful.'.format(_iter, repr(curr_node_info)))
            if new_state is None:
                if verbose > 2:
                    print('Iteration {}, Action {} failed.'.format(_iter, repr(curr_node_info)))
                    print(
                            'Iteration {}, Backtracking to {}.'.format(
                                    _iter, repr( self.sol_tree.nodes[ curr_node_id ][ 'info' ] ),
                            ),
                    )
                backtrack()
        # If current node is a Goal
        elif curr_node['type'] == 'G':
            subgoals = None
            # Skip goal refinement if already achieved
            # if temporal, check that the state as of t_now would meet this goal
            goal_done = False

            if is_temporal:
                temporal_goal = curr_node_info
                print( "TESTING GOAL: " + str( temporal_goal ) )
                if value_chronicle is not None and CI.verify_object_assertion(
                        self.state, value_chronicle, temporal_goal
                ):
                    print( "GOAL VERIFIED" )
                    # block clobbering
                    # initialize rollback data structures
                    temporal_restoration_tup: TemporalRestorationTuple = ([ ], [ ], [ ])
                    change_update_dict = { }
                    persistence_update_dict = { }
                    new_state = self.state.copy()
                    # print( "BEFORE GOAL DECOMP" )
                    # print( new_state )
                    # a goal needs its fact and does not cause it, so it is a persistence at its own time point
                    if CI.update_chronicle(
                            new_state, value_chronicle, [ ], [ (temporal_goal[ 0 ], *temporal_goal) ],
                            [ ], temporal_restoration_tup=temporal_restoration_tup,
                            change_update_dict=change_update_dict, persistence_update_dict=persistence_update_dict,
                    ):
                        # print( "AFTER GOAL DECOMP" )
                        # print( new_state )
                        goal_done = True


            else:
                state_var, arg, desired_val = curr_node_info
                if self.state.__dict__[ state_var ][ arg ] == desired_val:
                    goal_done = True
                    new_state = self.state.copy()
            if goal_done:
                curr_node[ 'status' ] = 'C'
                # no method was used, so there is nothing else to try here if a later step fails
                curr_node[ 'exhausted_methods' ] = True
                # if curr_node_id not in node_id_visit_order:
                node_id_visit_order.append( curr_node_id )
                subgoals = [ ]
                if is_temporal:
                    curr_node[ 'temporal_restoration_tup' ] = temporal_restoration_tup
                    time_point_add_lst: List[ int ] = temporal_restoration_tup[ 0 ]
                    # print( "TIME POINT ADD LIST" )
                    # print( time_point_add_lst )
                    toc_lst: List[ TOCSpecTuple ] = [ ("TOC", x) for x in time_point_add_lst ]
                    # update unordered
                    new_state.t_unordered += time_point_add_lst
                    # include TOC nodes as children
                    subgoals += toc_lst
                self._add_nodes_and_edges( curr_node_id, subgoals )
                self.state = new_state.copy()

                if self._verbose > 2:
                    print( 'Iteration {}, Goal {} already achieved'.format( _iter, repr( curr_node_info ) ) )
            else:
                # consider failure if next decomposition would exceed max depth
                if self.max_depth is None or curr_node[ "depth" ] < self.max_depth:
                    # If methods are available for refining the goal, use them.
                    while curr_node[ 'available_methods' ] != [ ]:
                        # get method instance
                        if curr_node[ 'selected_method_instances' ] is None:
                            method = curr_node[ 'available_methods' ][ 0 ]
                            curr_node[ 'selected_method' ] = method
                            # create method instance generator
                            if is_temporal:
                                curr_node[ 'selected_method_instances' ] = method(
                                        self.state.copy(), value_chronicle, curr_node_info,
                                )

                            else:
                                curr_node[ 'selected_method_instances' ] = method(
                                        self.state.copy(), *curr_node_info[ 1: ],
                                )
                        try:
                            # adjusted for temporal goal output and save info for back tracking

                            if is_temporal:
                                temporal_method_output: TemporalMethodOutput = next(
                                        curr_node[ 'selected_method_instances' ],
                                )
                                if temporal_method_output is not None:
                                    restoration_tup: RestorationTuple = temporal_method_output[ 0 ]
                                    reference_chronicle: ReferenceChronicle = restoration_tup[ 0 ]
                                    temporal_restoration_tup: TemporalRestorationTuple = restoration_tup[ 1 ]
                                    # these will handle temporal network rollback
                                    curr_node[ "temporal_restoration_tuple" ] = temporal_restoration_tup
                                    # this will handle object change and persistence rollback
                                    if reference_chronicle is not None:
                                        subgoals: List[ Union[ TemporalGoal, TemporalActionCall ] ] = \
                                            temporal_method_output[ 1 ]
                                        # adds a temporal order choice node for every new time point label
                                        time_point_add_lst: List[ int ] = temporal_restoration_tup[ 0 ]
                                        # include timepoints introduced without constraints
                                        for subgoal in subgoals:
                                            # goals
                                            if subgoal[ 1 ] in self.methods.goal_method_dict:
                                                tps = [ subgoal[ 0 ], ]
                                            # actions
                                            elif subgoal[ 0 ] in self.actions.action_dict:
                                                tps = [ *subgoal[ 1 ], ]
                                            else:
                                                raise (ValueError(
                                                        "Unsupported node in subgoals of " + str(
                                                                curr_node_info,
                                                        ) + ": " + str( subgoal ),
                                                ))
                                            for tp in tps:
                                                if all(
                                                        [
                                                            tp not in time_point_add_lst,
                                                            tp not in self.state.t_ordered,
                                                            tp not in self.state.t_unordered,
                                                        ],
                                                ):
                                                    time_point_add_lst.append( tp )  # type: ignore
                                        # print( "TIME POINT ADD LIST" )
                                        # print( time_point_add_lst )
                                        toc_lst: List[ TOCSpecTuple ] = [ ("TOC", x) for x in time_point_add_lst ]
                                        # update unordered
                                        reference_chronicle.t_unordered += time_point_add_lst
                                        # include TOC nodes as children
                                        subgoals += toc_lst
                                        new_state = reference_chronicle

                            else:
                                subgoals = next( curr_node[ 'selected_method_instances' ] )
                                new_state = self.state.copy()
                        # exhausted all instances of selected method select new method
                        except StopIteration:
                            # get next method
                            curr_node[ 'available_methods' ].pop( 0 )
                            if len( curr_node[ 'available_methods' ] ) > 0:

                                method = curr_node[ 'available_methods' ][ 0 ]
                                curr_node[ 'selected_method' ] = method
                                # create method instance generator
                                # print( curr_node_info )
                                if is_temporal:
                                    curr_node[ 'selected_method_instances' ] = method(
                                            self.state.copy(), value_chronicle, curr_node_info,
                                    )
                                else:
                                    curr_node[ 'selected_method_instances' ] = method(
                                            self.state.copy(), *curr_node_info[ 1: ],
                                    )
                        if subgoals is not None:
                            curr_node[ 'status' ] = 'C'
                            # may still be set from an earlier visit where the goal already held
                            curr_node[ 'exhausted_methods' ] = False
                            # if curr_node_id not in node_id_visit_order:
                            node_id_visit_order.append( curr_node_id )
                            self.state = new_state.copy()
                            _id = self._add_nodes_and_edges( curr_node_id, subgoals )
                            if verbose > 2:

                                print(
                                        'Iteration {}, Goal {} successfully refined\n Subgoals: {}'.format(
                                                _iter,
                                                repr( curr_node_info ),
                                                str( subgoals ),
                                        ),
                                )
                            break
            if subgoals is None:
                if verbose > 2:
                    print('Iteration {}, Goal {} refinement failed'.format(_iter, repr(curr_node_info)))
                    print(
                            'Iteration {}, Backtracking to {}.'.format(
                                    _iter, repr( self.sol_tree.nodes[ node_id_visit_order[ -1 ] ][ 'info' ] ),
                            ),
                    )
                curr_node[ 'exhausted_methods' ] = True
                backtrack()

        # If current node is a MultiGoal
        elif curr_node['type'] == 'M':
            subgoals = None
            unachieved_goals = self._goals_not_achieved(curr_node_id)
            if not unachieved_goals:
                curr_node['status'] = "C"
                # no method was used, so there is nothing else to try here if a later step fails
                curr_node[ 'exhausted_methods' ] = True
                node_id_visit_order.append( curr_node_id )
                subgoals = []
                if verbose > 2:
                    print('Iteration {}, MultiGoal {} already achieved'.format(_iter, repr(curr_node_info)))
            else:
                # consider failure if next decomposition would exceed max depth
                if self.max_depth is None or curr_node[ "depth" ] < self.max_depth:
                    # If methods are available for refining the multigoal, use them.
                    while curr_node[ 'available_methods' ] != [ ]:
                        # get method instance
                        if curr_node[ 'selected_method_instances' ] is None:
                            # get next method
                            method = curr_node[ 'available_methods' ][ 0 ]
                            curr_node[ 'selected_method' ] = method
                            # create method instance generator
                            curr_node[ 'selected_method_instances' ] = method( self.state.copy(), curr_node_info )
                        try:
                            subgoals = next( curr_node[ 'selected_method_instances' ] )
                        # exhausted all instances of selected method select new method
                        except StopIteration:
                            # get next method
                            curr_node[ 'available_methods' ].pop( 0 )
                            if len( curr_node[ 'available_methods' ] ) > 0:
                                method = curr_node[ 'available_methods' ][ 0 ]
                                curr_node[ 'selected_method' ] = method
                                # create method instance generator
                                curr_node[ 'selected_method_instances' ] = method( self.state.copy(), curr_node_info )
                        if subgoals is not None:
                            curr_node[ 'status' ] = 'C'
                            # may still be set from an earlier visit where the multigoal already held
                            curr_node[ 'exhausted_methods' ] = False
                            # if curr_node_id not in node_id_visit_order:
                            node_id_visit_order.append( curr_node_id )
                            _id = self._add_nodes_and_edges( curr_node_id, subgoals )
                            if verbose > 2:
                                print( 'Iteration {}, MultiGoal {} successfully refined'.format( _iter,
                                                                                            repr( curr_node_info ) ) )
                            break
            if subgoals is None:
                if verbose > 2:
                    print(
                        'Iteration {}, MultiGoal {} refinement failed'.format(_iter, repr(curr_node_info)))
                    print(
                            'Iteration {}, Backtracking to {}.'.format(
                                    _iter, repr( self.sol_tree.nodes[ curr_node_id ][ 'info' ] ),
                            ),
                    )
                curr_node[ 'exhausted_methods' ] = True
                curr_node[ 'available_methods' ] = iter( curr_node[ 'methods' ] )
                backtrack()
        # if temporal, verify that temporal goal is met
        # assumption is that temporal goals are verified when their anchor is t_now
        # new change assertions can only disrupt this if they have a time point
        # that is equal to the goal time point, but has not yet occurred
        # verify that the existing assertions entails the temporal goal
        # holds true and then place an equivalent persistence assertion to prevent
        # future clobbering
        elif curr_node['type'] == 'VG':
            parent_node_id = next( sol_tree.predecessors( curr_node_id ) )

            success_flag = False
            if is_temporal:
                # get goal from parent
                temporal_goal: TemporalGoal = sol_tree.nodes[ parent_node_id ][ 'info' ]
                new_state = self.state.copy()
                # test that the goal is entailed by the existing assertions
                success_flag = False
                if value_chronicle is not None and CI.verify_object_assertion(
                        new_state, value_chronicle, temporal_goal,
                ):
                    # initialize rollback data structures
                    temporal_restoration_tup: TemporalRestorationTuple = ([ ], [ ], [ ])
                    persistence_update_dict = dict()
                    # add persistence assertion equivalent to goal as guard against clobbering
                    # attempt chronicle update
                    change_update_dict = dict()
                    success_flag = CI.update_chronicle(
                            new_state,
                            value_chronicle,
                            [ ],
                            [ (temporal_goal[ 0 ], *temporal_goal) ],
                            [ ],
                            change_update_dict,
                            persistence_update_dict,
                            temporal_restoration_tup,
                    )
                    assert temporal_restoration_tup == ([ ], [ ], [ ])

            else:
                state_var, arg, desired_val = self.sol_tree.nodes[ parent_node_id ][ 'info' ]
                if self.state.__dict__[ state_var ][ arg ] == desired_val:

                    success_flag = True
                    new_state = self.state.copy()
            # on success change reference chronicle (state) and close node
            parent_node_info = self.sol_tree.nodes[ parent_node_id ][ 'info' ]
            if success_flag:
                curr_node[ 'status' ] = "C"
                if verbose > 2:
                    print( 'Iteration {}, Goal {} Verification successful.'.format( _iter, str( parent_node_info ) ) )
                curr_node[ 'status' ] = "C"
                node_id_visit_order.append( curr_node_id )
                self.state = new_state.copy()
            else:
                if verbose > 2:
                    print( 'Iteration {}, Goal {} Verification failed.'.format( _iter, str( parent_node_info ) ) )
                    print(
                            'Iteration {}, Backtracking to {}.'.format(
                                    _iter, repr( self.sol_tree.nodes[ curr_node_id ][ 'info' ] ),
                            ),
                    )
                backtrack()

        elif curr_node['type'] == 'VM':
            parent_node_id = next( sol_tree.predecessors( curr_node_id ) )
            unachieved_goals = self._goals_not_achieved(parent_node_id)
            if not unachieved_goals:
                curr_node['status'] = "C"
                if curr_node_id not in node_id_visit_order:
                    node_id_visit_order.append( curr_node_id )
            else:
                if verbose > 2:
                    curr_node_info = self.sol_tree.nodes[curr_node_id]['info']
                    print('Iteration {}, MultiGoal {} Verification failed.'.format(_iter,
                                                                                   repr(curr_node_info)))
                    print(
                            'Iteration {}, Backtracking to {}.'.format(
                                    _iter, repr( self.sol_tree.nodes[ curr_node_id ][ 'info' ] ),
                            ),
                    )
                backtrack()
        # adds time point to ordered_time_points and equivalent time constraint
        elif is_temporal and curr_node[ 'type' ] == "TOC":
            curr_node = sol_tree.nodes[ curr_node_id ]
            curr_node_info = curr_node[ 'info' ]
            curr_node_time_point = curr_node_info[ 1 ]
            success_flag = False
            # try setting equal to last node in t_ordered and then try strictly greater than
            # print( "CURRENT SEPARATION LIST" )
            # print( curr_node[ 'seperation_condition_lst' ] )
            while curr_node[ 'seperation_condition_lst' ] != [ ] and not (success_flag):
                separation_condition = curr_node[ 'seperation_condition_lst' ].pop( 0 )
                if value_chronicle is not None:
                    # attempt inserting temporal constraint
                    new_state = self.state.copy()

                    time_point_order_result = CI.order_time_point(
                            new_state, value_chronicle, curr_node_time_point, separation_condition,
                    )
                    success_flag, temporal_restoration_tup = time_point_order_result
                    # if successful update, close node
                    if success_flag:
                        curr_node[ 'status' ] = "C"
                        node_id_visit_order.append( curr_node_id )
                        self.state = new_state.copy()
                        assert temporal_restoration_tup is not None
                        curr_node[ "temporal_restoration_tuple" ] = temporal_restoration_tup
                        if verbose > 2:
                            print(
                                    'Iteration {}, Time point {} successfully placed in ordering'.format(
                                            _iter,
                                            repr( curr_node_info[ 1 ] ),
                                    ),
                            )
            if not success_flag:
                if verbose > 2:
                    print(
                            'Iteration {}, Time point {} was not able to be placed in the ordering'.format(
                                    _iter,
                                    repr( curr_node_info[ 1 ] ),
                            ),
                    )
                backtrack()
        # attempt to insert changes associated with temporal singleton action
        elif is_temporal and curr_node[ 'type' ] == "TSA":
            # collect time point and effects list
            curr_node = sol_tree.nodes[ curr_node_id ]
            curr_node_info = curr_node[ 'info' ]
            # time_point = curr_node_info[0]
            object_var_change_lst = curr_node_info[ 2 ]
            change_update_dict = dict()
            success_flag = False
            if value_chronicle is not None:
                # attempt chronicle update
                temporal_restoration_tup: TemporalRestorationTuple = ([ ], [ ], [ ])
                change_update_dict = { }
                persistence_update_dict = { }
                new_state = self.state.copy()
                # print( "BEFORE GOAL DECOMP" )
                # print( new_state )
                success_flag = CI.update_chronicle(
                        new_state, value_chronicle, object_var_change_lst, [ ],
                        [ ], temporal_restoration_tup=temporal_restoration_tup,
                        change_update_dict=change_update_dict, persistence_update_dict=persistence_update_dict,
                )
                assert temporal_restoration_tup == ([ ], [ ], [ ])
                # on success change reference chronicle (state) and close node
                if success_flag:
                    if verbose > 2:
                        print(
                                        'Iteration {}, TSA Node {}, succeeded'.format(
                                                _iter,
                                                repr( curr_node_info ),
                                        ),
                                ),

                    curr_node[ 'status' ] = "C"
                    node_id_visit_order.append( curr_node_id )
                    self.state = new_state
            if not success_flag:
                if verbose > 2:
                    print(
                            'Iteration {}, TSA Node {}, failed'.format(
                                    _iter,
                                    repr( curr_node_info ),
                            ),
                    )
                backtrack()
        else:
            raise (ValueError( curr_node[ 'type' ] + " ia an unsupported node type" ))
        # the node is only closed if it was refined successfully
        if is_temporal and curr_node[ 'status' ] == 'C':
            self._record_node_ids( curr_node_id, curr_node[ 'state' ], self.state )
        # if is_temporal:
        #     print( 'CURR STATE AFTER REFINE' )
        #     print( self.state.t_ordered )
        #     print( self.state.t_unordered )
        #     for k in value_chronicle.changes.keys():
        #         # print( value_chronicle.changes[ k ] )
        #         # print( self.state.changes[ k ] )
        #         print( value_chronicle.changes[ k ][ :self.state.changes[ k ] + 1 ] )
        #     for k in value_chronicle.persistences.keys():
        #         # print( value_chronicle.persistences[ k ] )
        #         # print( self.state.persistences[ k ] )
        #         print( value_chronicle.persistences[ k ][ :self.state.persistences[ k ] + 1 ] )

    # # ******************************        Class Method Declaration
    # ****************************************** #
    # def replan(self, state: State, fail_node_id: int, verbose: Optional[int] = 0) -> _p_type:
    #     """
    #     IPyHOP.replan(state_1, fail_node_id) tells IPyHOP to re-plan the solution tree given that the node with id
    #     *fail_node_id* has failed. The planning should be accomplished from a new initial state *state_1*,
    #     using whatever methods and actions IPyHOP was constructed
    #
    #     Additionally, you can add an optional argument called 'verbose' that tells IPyHOP how much debugging printout
    #     it should provide:
    #         * if verbose = 0 (the default), IPyHOP returns the solution but prints nothing;
    #         * if verbose = 1, it prints the initial parameters and the answer;
    #         * if verbose = 2, it also prints a message on each iteration;
    #         * if verbose = 3, it also prints info about what it's computing.
    #
    #     :param state: An instance of State class containing the collection of variable bindings representing
    #         the current/initial state in the planning problem.
    #     :param fail_node_id: The id of the failure node.
    #     :param verbose: [Optional] An integer specifying the level of verbosity for IPyHOP.
    #     :return: A list containing the solution plan.
    #     """
    #
    #     self.state = state.copy()
    #
    #     max_id = self._post_failure_modify(fail_node_id)
    #     parent_node_id, curr_node_id = self._backtrack(list(self.sol_tree.predecessors(fail_node_id))[0],
    #     fail_node_id)
    #
    #     self.iterations = self._planning(max_id, parent_node_id)
    #     assert is_tree(self.sol_tree), "Error! Solution graph is not a tree."
    #
    #     self.sol_plan = []
    #     # Store the planning solution as a list of actions to be executed.
    #     for node_id in dfs_preorder_nodes(self.sol_tree, source=0):
    #         if self.sol_tree.nodes[node_id]['type'] == 'A':
    #             if self.sol_tree.nodes[node_id]['tag'] == 'new':
    #                 self.sol_plan.append(self.sol_tree.nodes[node_id]['info'])
    #
    #     return self.sol_plan

    # # ******************************        Class Method Declaration        ****************************************** #
    # def replan(self, state: State, action_position: int, verbose: Optional[int] = 0,
    #            depth_step_size: Optional[int]=None) -> Union[Tuple[_p_type,int],bool]:
    #     """
    #     repairs stored solution tree for a failure occuring at action_position given
    #     the state of the world
    #     Parameters
    #     ----------
    #     state           :   State
    #                     world state after failure
    #     action_position :   int
    #                     index immediately after last successful plan action
    #     verbose         :   int
    #                     higher verbosity increases detail of output in stdout valid for {0,1,2,3}
    #     depth_step_size :   Optional[int]
    #                     if set will limit how deep the solution tree may expand, otherwise unlimited
    #
    #     Returns
    #     -------
    #     Union[_p_type,bool]
    #                     if planning succeeds return a tuple with the plan at index 0 and the index where
    #                     execution should resume at index 1, if planning fails returns False
    #
    #     """
    #     sol_tree = self.sol_tree
    #     # get root children for plan success validation
    #     original_task_list = [*sol_tree.successors(0)]
    #     # get node id of action
    #     dfs_node_ids = [*dfs_preorder_nodes( sol_tree )]
    #     # print(dfs_node_ids)
    #     dfs_action_node_ids = [ *filter( lambda x: sol_tree.nodes[ x ][ "type" ] == "A", dfs_node_ids ) ]
    #     # print(dfs_action_node_ids)
    #     fail_node_id = dfs_action_node_ids[ action_position ]
    #     # fail node should always be action so move up to parent node before start
    #
    #     node_id_stack = [ next( sol_tree.predecessors( fail_node_id ) ) ]
    #     state_stack = [ state.copy() ]
    #     node_id = node_id_stack[ 0 ]
    #     plan = []
    #     exec_preorder_index = action_position
    #     exec_plan_index = exec_preorder_index
    #     # problem state and node are stored in stacks
    #     # if node cannot be repaired try reparing parent
    #     # once repair complete simulate until problem or success
    #     # if problem place on stack and repeat repair process
    #     # if at any point in repair process the previous node on the stack is descendant of current problem,
    #     # pop from stack and continue repair procedure from previous node
    #     # print(exec_plan_index )
    #     while node_id_stack != []:
    #
    #         if verbose >= 3:
    #             print("Loop Head, Node Stack is: " + str( node_id_stack ) )
    #         # get top of stack
    #         node_id = node_id_stack[ 0 ]
    #         # root has no parent we have exhausted all methods
    #         if node_id == 0:
    #             break
    #         true_state = state_stack[ 0 ]
    #         # get parent id
    #         parent_id = next( sol_tree.predecessors( node_id ) )
    #         parent_node = sol_tree.nodes[ parent_id ]
    #
    #         # print( parent_id )
    #         # unexpand node
    #         sol_tree.remove_nodes_from( descendants( sol_tree, node_id ) )
    #         node = sol_tree.nodes[ node_id ]
    #         # print(node["info"])
    #         node[ "status" ] = "O"
    #         node[ 'available_methods' ] = [ *node[ 'methods' ] ] # CHANGE
    #         node[ "selected_method" ] = None
    #         node[ "state" ] = None
    #         # node[ "state" ] = true_state
    #         node[ "selected_method_instances" ] = None # CHANGE
    #
    #         # replace child with parent on stack
    #         node_id_stack[ 0 ] = parent_id
    #         # print(self.sol_tree.nodes[parent_id]["info"])
    #
    #         # there exists relevant methods we have not tried
    #         # propagate expansion downward, backtracking if needed but never higher than current node
    #         if node[ "available_methods" ] != []:
    #             self.state = true_state.copy()
    #             _iter, exec_id = self._planning(parent_id ,verbose=verbose)
    #             self.iterations += _iter
    #             if node[ "status" ] == "O":
    #                 continue
    #         # deadend move up
    #         else:
    #             # check if root is reached
    #             # if parent_id == 0:
    #             #     break
    #             # if so return to previous node on stack else continue traversing up
    #             prev_node = node_id_stack[ 1 ] if len( node_id_stack ) > 1 else None
    #             grandparent_id = next( sol_tree.predecessors( parent_id ) )
    #             # do this to prevent altering precondition guarantees
    #             # that is we have gone far enough up the tree that the previous node will be orphaned by repair
    #             if prev_node in descendants( sol_tree, grandparent_id ):
    #                 node_id_stack.pop(0)
    #                 state_stack.pop(0)
    #             continue
    #         # print("HERE_0")
    #         # get new plan
    #         # plan is actions in left-right order, ignore previously executed commands unless
    #         # needed to complete immediate goal/task
    #
    #         # don't reexecute tree branches prior to current failure point parent
    #         preorder_nodes = [*dfs_preorder_nodes( sol_tree )]
    #         exec_preorder_index = preorder_nodes.index( exec_id )
    #         # we care only about actions that still need to be executed
    #         plan = [*filter(lambda x: sol_tree.nodes[x]["type"] == "A", preorder_nodes)]
    #         plan_node_indices = [ *map( lambda x: preorder_nodes.index( x ), plan ) ]
    #         for i in range( len( plan_node_indices ) ):
    #             if plan_node_indices[ i ] >= exec_preorder_index:
    #                 exec_plan_index = i
    #                 break
    #         # print(exec_plan_index)
    #
    #         # plan going forward is stored in PyHOP object
    #
    #         # simulate new plan from current point
    #         # print("STATE")
    #         # print(true_state)
    #         act_plan = [ sol_tree.nodes[ x ][ "info" ] for x in plan ]
    #         sim_state, sim_index, sim_success = self.simulate_no_copy( true_state, act_plan, exec_plan_index )
    #         # if a problem occurs put state at failure and attempted node on stack
    #
    #         if not sim_success:
    #             state_stack.insert( 0, sim_state )
    #             node_id_stack.insert( 0, next( sol_tree.predecessors( plan[ sim_index ] ) ) )
    #             continue
    #         # print( "HERE_2" )
    #         # plan worked
    #         break
    #     # check for solution failure
    #     new_task_list = [*sol_tree.successors(0)]
    #     # plan repair failure
    #     if new_task_list != original_task_list:
    #         return False
    #     # plan repair success
    #     else:
    #         self.sol_plan = act_plan
    #         return act_plan, exec_plan_index
    #     # return self.sol_plan

    # ******************************        Class Method Declaration        ******************************************
    def _add_nodes_and_edges(self, parent_node_id: int, children_node_info_list: List[ Tuple ]):
        _id = None
        is_temporal = self.is_temporal
        parent_depth=self.sol_tree.nodes[parent_node_id]["depth"]
        for child_node_info in children_node_info_list:
            _id = self.get_next_id()
            # TOC nodes are when the planner decides to add a node to the ordered nodes
            if is_temporal and child_node_info[ 0 ] == "TOC":
                self.sol_tree.add_node(
                        _id, info=child_node_info, type='TOC', status='O', state=None,
                        depth=parent_depth + 1, seperation_condition_lst=[ *default_separation_condition_tup ],
                        tag='new', next_node_id_iter=None, next_node_id=None, temporal_restoration_tuple=None,
                )
                self.sol_tree.add_edge( parent_node_id, _id )
            # TSA nodes bundle action effects by timepoint
            elif is_temporal and child_node_info[ 0 ] == "TSA":
                self.sol_tree.add_node(
                        _id, info=child_node_info, type='TSA', status='O', state=None,
                        depth=parent_depth + 1,
                        tag='new', next_node_id_iter=None, next_node_id=None,
                )
                self.sol_tree.add_edge( parent_node_id, _id )
            elif isinstance( child_node_info, MultiGoal ):  # equivalent to type(child_node_info) == MultiGoal
                relevant_methods = self.methods.multigoal_method_dict[child_node_info.goal_tag]
                self.sol_tree.add_node(_id, info=child_node_info, type='M', status='O', state=None,
                        selected_method=None, available_methods=[ *relevant_methods ],
                        methods=relevant_methods, selected_method_instances=None, depth=parent_depth + 1,
                        tag='new', exhausted_methods=False, next_node_id_iter=None, next_node_id=None
                )
                self.sol_tree.add_edge(parent_node_id, _id)
            elif child_node_info[0] in self.methods.task_method_dict:
                relevant_methods = self.methods.task_method_dict[child_node_info[0]]
                self.sol_tree.add_node(_id, info=child_node_info, type='T', status='O', state=None,

                selected_method = None, available_methods = [ *relevant_methods ],
                methods = relevant_methods, selected_method_instances = None, depth = parent_depth + 1, tag='new',
                exhausted_methods=False, next_node_id_iter=None, next_node_id=None)
                self.sol_tree.add_edge(parent_node_id, _id)

            elif child_node_info[0] in self.actions.action_dict:
                action = self.actions.action_dict[child_node_info[0]]
                self.sol_tree.add_node(
                        _id, info=child_node_info, type='A', status='O', action=action, tag='new',
                        next_node_id_iter=None, next_node_id=None, depth=parent_depth + 1, state=None,
                )
                self.sol_tree.add_edge(parent_node_id, _id)
                # if temporal, make spot for temporal restoration tuple
                # this will be used to restore temporal network during back tracking
                if is_temporal:
                    self.sol_tree.nodes[ _id ][ "temporal_restoration_tuple" ]: Optional[
                        TemporalRestorationTuple ] = None
                    self.sol_tree.nodes[ _id ][ "temporal_singleton_action_lst" ] = None

            elif child_node_info[ 0 ] in self.methods.goal_method_dict or (
                    is_temporal and child_node_info[ 1 ] in self.methods.goal_method_dict):
                if is_temporal:
                    goal_label_idx = 1
                else:
                    goal_label_idx = 0
                relevant_methods = self.methods.goal_method_dict[ child_node_info[ goal_label_idx ] ]
                self.sol_tree.add_node(_id, info=child_node_info, type='G', status='O', state=None,
                selected_method = None, available_methods = [ *relevant_methods ],
                methods = relevant_methods, selected_method_instances = None, depth = parent_depth + 1, tag='new',
                        exhausted_methods=False, next_node_id_iter=None, next_node_id=None, )


                # if temporal, make spot for temporal restoration tuple
                # this will be used to restore temporal network during back tracking
                if is_temporal:
                    self.sol_tree.nodes[ _id ][ "temporal_restoration_tuple" ]: Optional[
                        TemporalRestorationTuple ] = None
                self.sol_tree.add_edge( parent_node_id, _id )
        if self.sol_tree.nodes[parent_node_id]['type'] == 'G':
            _id = self.get_next_id()
            self.sol_tree.add_node(_id, info='VerifyGoal', type='VG', status='O', depth=parent_depth+1, next_node_id_iter=None,
                    next_node_id=None, state=None, )
            self.sol_tree.add_edge(parent_node_id, _id)
        elif self.sol_tree.nodes[parent_node_id]['type'] == 'M':
            _id = self.get_next_id()
            self.sol_tree.add_node(_id, info='VerifyMultiGoal', type='VM', status='O', depth=parent_depth+1, next_node_id_iter=None,
                    next_node_id=None, state=None, )
            self.sol_tree.add_edge(parent_node_id, _id)
        return _id

    # ******************************        Class Method Declaration        ****************************************** #
    # NO LONGER NEEDED
    # def _post_failure_modify(self, fail_node_id):
    #
    #     rev_pre_ord_nodes = reversed(list(dfs_preorder_nodes(self.sol_tree, source=0)))
    #
    #     for node_id in rev_pre_ord_nodes:
    #
    #         c_node = self.sol_tree.nodes[node_id]
    #         c_node['status'] = 'O'
    #
    #         if node_id == fail_node_id:
    #             break
    #
    #         c_type = c_node['type']
    #         if c_type == 'T' or c_type == 'G' or c_type == 'M':
    #             c_node['state'] = None
    #             c_node['selected_method'] = None
    #             c_node['available_methods'] = [*c_node['methods']]
    #             c_node[ "selected_method_instances" ] = None
    #             descendant_list = list(descendants(self.sol_tree, node_id))
    #             self.sol_tree.remove_nodes_from(descendant_list)
    #
    #     max_id = -1
    #     for node_id in self.sol_tree.nodes:
    #         if node_id >= max_id:
    #             max_id = node_id + 1
    #         if 'state' in self.sol_tree.nodes[node_id]:
    #             if self.sol_tree.nodes[node_id]['status'] == 'C':
    #                 self.sol_tree.nodes[node_id]['state'] = self.state.copy()
    #             else:
    #                 self.sol_tree.nodes[node_id]['state'] = None
    #
    #     return max_id

    # ******************************        Class Method Declaration        ****************************************** #

    # resets node currently being probed
    # if there are no other options for the next node of the last visited node, reopen previous node
    ### CURRENT PROBLEM ###
    # types of backtrack: right sibling, parent, rightmost descendant of left sibling
    # conversely going forward: left sibling, child, the first right sibling of an ancestor going up the tree
    # when backtracking to task/goal the next_node_id will point to original first child (no longer in tree)
    # resetting the next_node or iter causes backtracking to root (exact reason unclear)
    # resetting selected_method and method iter with above causes infinite loop (cant determine previous attempts)
    # restting state with next_node+ gives incorrect plan
    # likely needs to manipulate current prev_node and the one before
    # resets the current prev_node
    # reopens the previous prev_node and makes the planners current state the same as the previous prev_node state
    # parameters:
    #   closed_node_backtrack: not used, the case is determined from next_node_id of the last visited node
    # returns: None
    # assumptions: nodes are undone in the reverse of the order they were visited
    # limitations: only removes the direct children of a node, deeper ones have to be gone already
    def _backtrack(self, closed_node_backtrack=False):
        print( "ROLLBACK" )
        # localization
        is_temporal = self.is_temporal
        value_chronicle = self.value_chronicle
        node_id_visit_order = self.node_id_visit_order
        sol_tree = self.sol_tree
        prev_node_id = node_id_visit_order[ -1 ]
        prev_node = sol_tree.nodes[ prev_node_id ]
        curr_node_id = prev_node[ 'next_node_id' ]
        # curr_node_id should only be None if prev_node_id has exhausted potential next nodes
        # need to reopen previous node
        print( "PREV NODE" )
        print( prev_node[ "info" ] )
        print( "FAILED NODE ID" )
        print( curr_node_id )

        if curr_node_id is None:
            print( "CLOSED BACKTRACK" )
            # reopen last node closed
            prev_node[ 'status' ] = 'O'

            prev_node[ 'next_node_id_iter' ] = None

            node_id_visit_order.pop( -1 )
            # restore state and task list prior to closing the last node
            dfs_successor_dict = dfs_successors( self.sol_tree, prev_node_id )
            if prev_node[ 'type' ] != 'root':
                if prev_node_id in dfs_successor_dict.keys():
                    sol_tree.remove_nodes_from( dfs_successor_dict[ prev_node_id ] )
            # # # reset fields that are type-specifc
            # if prev_node[ 'type' ] in [ 'G', 'M', 'T' ]:
            #     relevant_methods = prev_node[ 'methods' ]
            #     prev_node[ 'selected_method' ] = None
            #     prev_node[ 'available_methods' ] = [ *relevant_methods ]
            #     prev_node[ 'selected_method_instances' ] = None
            #     prev_node[ 'exhausted_methods' ] = False
            # if prev_node[ 'type' ] == 'TOC':
            #     prev_node[ 'seperation_condition_lst' ] = [ *default_separation_condition_tup ]
            if 'temporal_restoration_tuple' in prev_node.keys():
                # print( prev_node[ 'temporal_restoration_tuple' ] )
                # print( "BEFORE ROLLBACK STN" )
                # print( [ *value_chronicle.temporal_network.min_stn.nodes ] )
                # print( "BEFORE ROLLBACK STATE" )
                # print( [ *self.state.t_ordered ] )
                # print( [ *self.state.t_unordered ] )
                if prev_node[ 'temporal_restoration_tuple' ] is not None:
                    value_chronicle.temporal_network.restore_graph(
                            *prev_node[ 'temporal_restoration_tuple' ],
                    )
                prev_node[ 'temporal_restoration_tuple' ] = None
                # print( "AFTER ROLLBACK STN" )
                # print( [ *value_chronicle.temporal_network.min_stn.nodes ] )
                # print( "AFTER ROLLBACK STATE" )
                # print( [ *prev_node[ "state" ].t_ordered ] )
                # print( [ *prev_node[ "state" ].t_unordered ] )

            self.state = prev_node[ 'state' ].copy()
            prev_node[ "state" ] = None
        else:
            # reset current node to state at creation
            curr_node = sol_tree.nodes[ curr_node_id ]
            print( "FAILED NODE" )
            print( curr_node[ "info" ] )
            # if is_temporal:
            #     print( "CURRENT ORDERED TIME POINTS" )
            #     print( curr_node[ "state" ].t_ordered )
            #     print( "PREVIOUS ORDERED TIME POINTS" )
            #     print( prev_node[ "state" ].t_ordered )
            curr_node[ 'status' ] = 'O'
            curr_node[ 'next_node_id_iter' ] = None
            curr_node[ 'next_node_id' ] = None

            # print( prev_node )
            curr_type = curr_node[ 'type' ]
            # remove current node children
            dfs_successor_dict = dfs_successors( self.sol_tree, curr_node_id )
            if curr_node_id in dfs_successor_dict.keys():
                sol_tree.remove_nodes_from( dfs_successor_dict[ curr_node_id ] )
            # reset fields that are type-specifc
            if curr_type in [ 'G', 'M', 'T' ]:
                relevant_methods = curr_node[ 'methods' ]
                curr_node[ 'selected_method' ] = None
                curr_node[ 'available_methods' ] = [ *relevant_methods ]
                curr_node[ 'selected_method_instances' ] = None
                curr_node[ 'exhausted_methods' ] = False
            if curr_type in [ 'TOC', ]:
                curr_node[ 'seperation_condition_lst' ] = [ *default_separation_condition_tup ]
            # rollback changes to value chronicle

            if is_temporal and value_chronicle is not None:
                # print( "BEFORE ROLLBACK STN" )
                # print( [ *value_chronicle.temporal_network.min_stn.nodes ] )
                # print( "BEFORE ROLLBACK STATE" )
                # print( [ *self.state.t_ordered ] )
                # print( [ *self.state.t_unordered ] )
                # for k in value_chronicle.changes.keys():
                #     # print( value_chronicle.changes[ k ] )
                #     # print( self.state.changes[ k ] )
                #     print( value_chronicle.changes[ k ][ :self.state.changes[ k ] + 1 ] )
                # for k in value_chronicle.persistences.keys():
                #     # print( value_chronicle.persistences[ k ] )
                #     # print( self.state.persistences[ k ] )
                #     print( value_chronicle.persistences[ k ][ :self.state.persistences[ k ] + 1 ] )
                if 'temporal_restoration_tuple' in curr_node.keys() and curr_node[
                    'temporal_restoration_tuple' ] is not None:
                    value_chronicle.temporal_network.restore_graph(
                            *curr_node[ 'temporal_restoration_tuple' ],
                    )
                    curr_node[ 'temporal_restoration_tuple' ] = None

                # print( "AFTER ROLLBACK STN" )
                # print( [ *value_chronicle.temporal_network.min_stn.nodes ] )
                # print( "AFTER ROLLBACK STATE" )
                # if curr_node[ 'state' ] is not None:
                #     print( [ *curr_node[ "state" ].t_ordered ] )
                #     print( [ *curr_node[ "state" ].t_unordered ] )
                #     for k in value_chronicle.changes.keys():
                #         # print( value_chronicle.changes[ k ] )
                #         # print( curr_node[ "state" ].changes[ k ] )
                #         print( value_chronicle.changes[ k ][ :curr_node[ "state" ].changes[ k ] + 1 ] )
                #     for k in value_chronicle.persistences.keys():
                #         # print( value_chronicle.persistences[ k ] )
                #         # print( curr_node[ "state" ].persistences[ k ] )
                #         print( value_chronicle.persistences[ k ][ :curr_node[ "state" ].persistences[ k ] + 1 ] )
                # else:
                #     print( None )
            # self.state = curr_node[ 'state' ].copy()
            curr_node[ 'state' ] = None

        # the bounds were restored above, the constraints behind them have to go as well
        if is_temporal and value_chronicle is not None:
            value_chronicle.temporal_network.forget_newest_constraints( self.state.temporal_constraints )

        # avoid backtracking to current node
        prev_node[ 'next_node_id' ] = None

        # print( "PREV NODE BACKTRACK" )
        # print( prev_node[ "info" ] )
        # print( prev_node[ 'state' ] )

        return



    # ******************************        Class Method Declaration        ****************************************** #
    def _goals_not_achieved(self, multigoal_node_id):
        # insure that all subgoal of multigoal are achieved
        multigoal = self.sol_tree.nodes[multigoal_node_id]['info']
        unachieved = {}
        for name in vars(multigoal):
            if name == '__name__' or name == 'goal_tag':
                continue
            for arg in vars(multigoal).get(name):
                val = vars(multigoal).get(name).get(arg)
                if val != vars(self.state).get(name).get(arg):
                    # want arg_value_pairs.name[arg] = val
                    if not unachieved.get(name):
                        unachieved.update({name: {}})
                    unachieved.get(name).update({arg: val})
        return unachieved

    # ******************************        Class Method Declaration        ****************************************** #
    def simulate(self, state: State, start_ind=0) -> List:
        """
        Simulates the generated plan on the given state

        :param state: An instance of State class containing the collection of variable bindings representing
            the current in the planning problem.
        :param start_ind: An integer specifying the index of the command in the generated plan to simulate from.
        :return: A list of states that the system transitions through during simulation of the plan.
        """
        state_list = [state.copy()]
        state_copy = state.copy()
        plan = self.sol_plan[start_ind:]
        for action in plan:
            self.actions.action_dict[action[0]](state_copy, *action[1:])
            state_list.append(state_copy.copy())
        return state_list

    def simulate_no_copy(self, state: State, act_plan: List[Tuple], start_ind=0) -> List:
        """
        Simulates the generated plan on the given state without keeping intermediate states

        :param state: An instance of State class containing the collection of variable bindings representing
            the current in the planning problem.
        :param start_ind: An integer specifying the index of the command in the generated plan to simulate from.
        :return: last state not None and index in plan where this occured
        """
        prev_state = state.copy()
        curr_state = prev_state
        # print("SIMULATE")
        for i, action in enumerate( act_plan[ start_ind: ] ):
            curr_state = self.actions.action_dict[action[0]](prev_state, *action[1:])
            if curr_state is None:
                return ( prev_state, start_ind + i, False )
            prev_state = curr_state
        return ( curr_state, len( act_plan ) - 1, True )
    # ******************************        Class Method Declaration        ****************************************** #
    def blacklist_command(self, command: Tuple):
        """
        Blacklists a provided command. Blacklisted commands will fail during planning.

        :param command: A tuple representing a command instance that should be blacklisted.
        """
        self.blacklist.add(command)

    # ******************************        Class Method Declaration        ****************************************** #
    def get_next_id(self):
        """
                Used to ensure all nodes have unique id

        """
        self.id_counter += 1
        return self.id_counter

    # ******************************        Class Method Declaration        ****************************************** #
    # returns true if the new state for the node at node_id is equal to any state on the path from that node
    # to the root, else returns false
    def branch_cyclic( self, new_state: State, node_id: int ) -> bool:
        if self.branch_cycle_check_flag:
            sol_tree = self.sol_tree
            sol_tree_nodes = sol_tree.nodes
            node_ancestors = ancestors( sol_tree, node_id )
            # do want to look at root which is stateless
            node_ancestors.remove(0)
            ancestor_states = map( lambda x: sol_tree_nodes[x]["state"], node_ancestors )

            return any( new_state == a_node_state for a_node_state in ancestor_states )
        else:
            return False

    # # ******************************        Class Method Declaration        ****************************************** #
    # def is_dependency_of(self, node_1_id: int, node_2_id: int) -> bool:
    #     """
    #             returns True if node_2 occurs after node_1 in preorder sort or is node_1
    #
    #     """
    #     # get tree in preorder
    #     preorder_nodes = dfs_preorder_nodes( 0 )
    #     if preorder_nodes.index( node_1_id ) <= preorder_nodes.index( node_1_id ):
    #         return True

    # ******************************        Class Method Declaration        ****************************************** #
    #
    def hddl_plan_str( self, name_mapping: Optional[Dict[str,str]]=None ) -> str:
        """
        Get IPC plan solution tree str representation of IPyHOPPER solution tree

        Parameters
        ----------
        name_mapping    :   Optional[Dict[str,str]]
                        dictionary mapping every IPyHOPPER term to desired string representation

        Returns
        -------
        str
                        IPyHOPPER plan in IPC format using str
        """
        sol_tree = self.sol_tree
        # output header
        output_str = "==>\n"
        # plan
        preorder_node_ids = [ *dfs_preorder_nodes( sol_tree ) ]
        dfs_action_node_ids = [ *filter( lambda x: sol_tree.nodes[ x ][ "type" ] == "A", preorder_node_ids ) ]
        dfs_action_nodes = [*map( lambda x: (x, sol_tree.nodes[ x ]), dfs_action_node_ids )]
        # unpack each action into string
        for node_id, node in dfs_action_nodes:
            # id
            output_str += str(node_id) + " "
            # action name and arguements
            for arg in node[ "info" ]:
                arg_str = str( arg )
                if name_mapping is not None:
                    arg_str = name_mapping[ arg_str ]
                output_str += arg_str + " "
            output_str += "\n"
        # decomposition
        output_str += "\n"
        dfs_nonaction_node_ids = [ *filter( lambda x: sol_tree.nodes[ x ][ "type" ] != "A", preorder_node_ids ) ]
        dfs_nonaction_nodes = [ *map( lambda x: (x, sol_tree.nodes[ x ]), dfs_nonaction_node_ids ) ]
        # unpack each method into string
        for node_id, node in dfs_nonaction_nodes:
            node_info = node[ "info" ]
            # root node
            if node_id == 0:
                output_str += node_info[ 0 ] + " "
                # top level children
                for child_id in neighbors( sol_tree, node_id ):
                    output_str += str(child_id) + " "

            else:
                # all other nonprimitive nodes
                # id
                output_str += str( node_id ) + " "
                # method name and arguments
                for arg in node[ "info" ]:
                    arg_str = str( arg )
                    if name_mapping is not None:
                        arg_str = name_mapping[ arg_str ]
                    output_str += arg_str + " "
                # subtasks
                output_str += "-> "
                # method of decomposition
                try:
                    decomp_str = node["selected_method"].func.__name__
                except AttributeError:
                    decomp_str = node[ "selected_method" ].__name__
                if name_mapping is not None:
                    decomp_str = name_mapping[ decomp_str ]
                output_str += decomp_str + " "
                # child node ids
                for child_id in neighbors( sol_tree, node_id ):
                    output_str += str(child_id) + " "
            output_str += "\n"
        output_str += "<==\n"
        return output_str


    def read_SHOP( self, SHOP_sol_tree_path: str, initial_state: State ):
        """
        Replicate SHOP solution tree in IPyHOPPER

        Parameters
        ----------
        SHOP_sol_tree_path      :   str
                                file path to SHOP tree (IPC format)
        initial_state           :   State
                                state at start of the plan

        Returns
        -------

        """
        re_shop_top_level = self.re_shop_top_level
        re_task= self.re_task
        # make empty solution tree
        self.plan( { }, [ ] )
        # read in SHOP tree
        with open( SHOP_sol_tree_path, "r" ) as f:
            shop_str = f.read()
        # list of match tuples
        top_level = re_shop_top_level.findall( shop_str )
        # add nodes first
        sol_tree = self.sol_tree
        info_dict = dict()
        info_dict[ 0 ] = { "info": ("root",), "type": "D", "status": 'NA', "depth": 0 }
        # get child node ids
        child_id_set = set()
        # for each tuple add node and edges
        for str_tuple in top_level:
            # id as int
            task_id = int( str_tuple[ 0 ] )
            # find name (grab first match for name) and clean
            parameter_list = [ ]
            for i, parameter in enumerate( re_task.findall( str_tuple[ 1 ] ) ):
                parameter_list.append( clean_string( parameter ) )
            task_name = parameter_list[ 0 ]
            # build node dict
            case = "A" if str_tuple[ 2 ] == "" else "T"
            info_dict[ task_id ] = {
                "info": tuple( parameter_list ),
                "type": case,
                "status": 'C',
                "state": None,
                "depth": None
            }
            methods = self.methods
            actions = self.actions
            # make tree skeleton
            if case == "T":
                # attach correct methods
                child_ids = str_tuple[ 3 ].split()
                method_name = clean_string( child_ids.pop( 0 ) )
                # allows for partial function currying
                try:
                    # partial case
                    selected_method_name = [ *filter( lambda x: x.func.__name__ == method_name, methods.task_method_dict[ task_name ] ) ][0]
                except AttributeError:
                    # normal case
                    selected_method_name = [ *filter( lambda x: x.__name__ == method_name, methods.task_method_dict[ task_name ] ) ][0]
                except KeyError:
                    # method not found
                    raise KeyError("Input tree contains method, " + method_name +
                                   ", but no method of this name was found in the domain definition")
                except IndexError:
                    # method not found
                    raise KeyError("Input tree contains method, " + method_name +
                                   ", but no method of this name was found in the domain definition")

                info_dict[ task_id ].update(
                    {
                        "selected_method": selected_method_name,
                        "available_methods": [ *methods.task_method_dict[ task_name ] ],
                        "methods": [ *methods.task_method_dict[ task_name ] ],
                        "selected_method_instances": None,
                    }
                )
                # add children
                child_id_list = [ *map( int, child_ids ) ]
                task_from_edge_list = [ *map( lambda x: (task_id, x), child_id_list ) ]
                sol_tree.add_edges_from( task_from_edge_list )
                # any task that is a child may never be an
                child_id_set |= { *child_id_list }
            # name action
            else:
                action_func = actions.action_dict[ task_name ]
                info_dict[ task_id ].update(
                    {
                        "action": action_func,
                    }
                )
        # get all top level tasks and add as root children
        top_level_task_id_list = [ *sorted( { *sol_tree.nodes } - child_id_set - { 0 } ) ]
        root_child_edges = map( lambda x: (0, x), top_level_task_id_list )
        sol_tree.add_edges_from( root_child_edges )
        # fill in node info for all nodes
        for node_id in sol_tree.nodes:
            node = sol_tree.nodes[ node_id ]
            for k, v in info_dict[ node_id ].items():
                node[ k ] = v
        # get plan node ids
        sol_tree_nodes = sol_tree.nodes
        plan_node_ids = [*filter( lambda x: sol_tree_nodes[x]["type"] == "A", dfs_preorder_nodes(sol_tree) )]
        sol_plan = [*map( lambda x: sol_tree_nodes[x]["info"], plan_node_ids )]
        self.sol_plan = sol_plan
        # simulate state progression
        state_list = self.simulate( initial_state, start_ind=0 )
        # in reverse order assign states to ancestors
        for act_id, act_state in zip(reversed(plan_node_ids), reversed(state_list[:-1])):
            ancestor_id_set = ({*ancestors(sol_tree,act_id)} - {0}) | {act_id}
            for ancestor_id in ancestor_id_set:
                sol_tree_nodes[ancestor_id]["state"] = act_state.copy()
        # for methods without action descendants copy from left
        preorder_node_ids = [*dfs_preorder_nodes(sol_tree)]
        rev_preorder_node_ids = [*reversed(preorder_node_ids)]
        for i in range(len(preorder_node_ids)):
            node_id = rev_preorder_node_ids[i]
            # method without action descendant
            if node_id != 0 and ( "state" not in sol_tree_nodes[ node_id ].keys() or sol_tree_nodes[ node_id ][ "state" ] is None ):
                # tail end
                if node_id == rev_preorder_node_ids[0]:
                    sol_tree_nodes[ node_id ][ "state" ] = state_list[-1].copy()
                # base case
                else:
                    next_node_id = rev_preorder_node_ids[i-1]
                    sol_tree_nodes[ node_id ][ "state" ] = sol_tree_nodes[ next_node_id ][ "state" ].copy()
        # set depth
        node_depth = 0
        for parent_id, child_id_list in bfs_successors(sol_tree,0):
            node_depth = sol_tree_nodes[parent_id]["depth"] + 1
            for node_id in child_id_list:
                sol_tree_nodes[ node_id ][ "depth" ] = node_depth
        self.id_counter = max( sol_tree.nodes )
        return







# takes PDDL strings and makes them assignable to python boundVars
def clean_string( input_str: str ) -> str:
    # ? must be removed
    new_str = input_str.replace( "?", "" )
    # ! must be removed
    new_str = new_str.replace( "!", "" )
    # - must be replaced with _
    new_str = new_str.replace( "-", "__" )
    # PDDL is case insensitive so we are going to make everything lower case
    new_str = new_str.lower()
    # we cannot allow keywords
    if keyword.iskeyword(new_str):
        new_str += "___"
    # remove leading and trailing
    new_str = new_str.strip()
    return new_str

# ******************************************    Class Declaration End       ****************************************** #
# ******************************************    Demo / Test Routine         ****************************************** #
if __name__ == '__main__':
    raise NotImplementedError("Test run / Demo routine for IPyHOP isn't implemented.")

"""
Author(s): Yash Bansod and Paul Zaidins
Repository: https://github.com/pzaidins2/IPyHOP
"""
