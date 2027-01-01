#!/usr/bin/env python
"""
File Description: class and methods for manipulating temporal constraints in the form of simple temporal networks
"""

from collections import Counter
from copy import deepcopy
from typing import Collection, Dict, List, Optional, Tuple, Union, cast

from networkx import Graph

# STN typing
NetEdgeInput = Tuple[int,int,Dict[str,int]]
# edge (x,y,{"min_delta_t":a, "max_delta_t": b}) is x >= y + a and x <= y + b EQUIV b >= x-y >= a EQUIV -a <= y-x <= -b
TemporalConstraint = Tuple[int,str,int,int]
# test constraint (x,@,y,z) = x @ y + z

# type alias for tuple containing everything for temporal graph restoration
# (node_add_lst: List[ int ],
#  edge_add_lst: List[ NetEdgeInput ],
#  edge_remove_lst: List[ NetEdgeInput ], )
TemporalRestorationTuple = Tuple[ List[ int ], List[ NetEdgeInput ], List[ NetEdgeInput ] ]
# keyword TOC followed by time point label
TOCSpecTuple = Tuple[ str, int ]


# class for representing and manipulating temporal networks
class TemporalNetwork:
    # initialize empty minimal temporal network, a node -1 and -2 are generated corresponding to the first and last
    # time points respectively
    # t_min: the earliest time a time point may instantiate to
    # t_max: the latest time a time point may instantiate to
    def __init__( self, t_min: int, t_max: int ):
        # edges in graphs must only be in lexicographical order
        # minimal STN
        self.min_stn = Graph()
        if t_min >= t_max:
            raise ValueError("Maximum time point value must be greater than minimum time point value")
        self.t_min = t_min
        self.t_max = t_max
        self.last_time_point_label = -1
        # constraints in effect exactly as they were added, oldest first
        # min_stn only has the tightest bounds they lead to together, so a constraint cannot be taken out of it directly
        self.constraint_lst: List[ TemporalConstraint ] = [ ]

    # remove constraints from anywhere in the network, not only the newest, and recompute the tightest bounds
    # parameters:
    #   indices: positions in constraint_lst of the constraints to remove
    # returns: None
    # assumptions: every constraint in the network was added with add_temporal_constraints_from
    # limitations: restoration tuples from before the removal can no longer be used with restore_graph
    #   time points that are left without any constraint are removed too
    #   recomputing is slow compared to restore_graph, use that to undo the newest constraints
    def remove_temporal_constraints( self, indices: Collection[ int ] ):
        remaining_lst: List[ TemporalConstraint ] = [
            x for i, x in enumerate( self.constraint_lst ) if i not in indices
        ]
        self.constraint_lst = [ ]
        self.min_stn.clear()
        # cannot fail, removing constraints only loosens the bounds
        self.add_temporal_constraints_from( remaining_lst )

    # forget the newest constraints after restore_graph has undone their effect on the bounds
    # parameters:
    #   count: number of constraints to keep, the oldest ones
    # returns: None
    # assumptions: restore_graph was called with the restoration tuples of the forgotten constraints
    # limitations: does not change the bounds
    def forget_newest_constraints( self, count: int ):
        del self.constraint_lst[ count: ]

    # assign every time point the earliest time that respects the network
    # parameters: none
    # returns: dictionary with every time point label as a key and its time as the value, time point 0 is at t_min
    # assumptions: time point 0 is the first time point, and the network is minimal (add_temporal_constraints_from
    #   keeps it minimal), so the earliest times satisfy all constraints together
    # limitations: raises ValueError if a time point has no edge to time point 0 or could be earlier than it
    def assign_values_to_time_points(self) -> Dict[ int, int ]:
        value_dict: Dict[ int, int ] = { 0: self.t_min }
        for time_point in self.min_stn.nodes:
            time_point = cast( int, time_point )
            offset_bounds: Optional[ Tuple[ int, int ] ] = self.get_offset_bounds( 0, time_point )
            # guessing a time here could give a schedule that breaks a constraint
            if offset_bounds is None:
                raise ValueError( "Time point " + str( time_point ) + " is not linked to time point 0" )
            earliest_offset: int = offset_bounds[ 0 ]
            if earliest_offset < 0:
                raise ValueError( "Time point " + str( time_point ) + " could be earlier than time point 0" )
            value_dict[ time_point ] = self.t_min + earliest_offset
        return value_dict

    # returns True if tp_0 cannot be greater than or equal to tp_1
    def is_strictly_less_than(self, tp_0: int, tp_1: int, offset=0) -> bool:
        # same time point: tp < tp + offset only when offset is positive
        if tp_0 == tp_1:
            return offset > 0
        edge_01 = self.find_edge( tp_0, tp_1 )
        if edge_01 is None:
            return False
        if edge_01[ 2 ][ "max_delta_t" ] < offset:
            return True
        else:
            return False

    # returns True if tp_0 cannot be greater than tp_1
    def is_strictly_less_than_or_equal(self, tp_0: int, tp_1: int, offset=0) -> bool:
        # same time point: tp <= tp + offset only when offset is non-negative
        if tp_0 == tp_1:
            return offset >= 0
        edge_01 = self.find_edge( tp_0, tp_1 )
        print( [ *self.min_stn.edges ] )
        print( edge_01 )
        if edge_01 is None:
            return False
        if edge_01[ 2 ][ "max_delta_t" ] <= offset:
            return True
        else:
            return False

    # returns True if tp_0 must be equal to tp_1
    def is_strictly_equal(self, tp_0: int, tp_1: int, offset=0) -> bool:
        if tp_0 == tp_1:
            if offset != 0:
                return False
            else:
                return True
        edge_01 = self.find_edge( tp_0, tp_1 )
        if edge_01 is None:
            return False
        if edge_01[ 2 ][ "max_delta_t" ] == offset and edge_01[ 2 ][ "min_delta_t" ] == offset:
            return True
        else:
            return False

    # given a list of time points, returns a list of time points where all time points could have unique values
    # favors keeping time points by order in list (given two time points of equal value, removes the later one)
    def unique_value_time_points(self, time_point_list: List[ int ]) -> List[ int ]:
        # empty case
        if time_point_list == [ ]:
            return [ ]
        # localize variables
        min_stn = self.min_stn
        is_strictly_equal = self.is_strictly_equal
        # first time point cant be duplicate of earlier time point
        unique_value_time_point_lst: List[ int ] = [ time_point_list[ 0 ] ]
        # for every remaining time point, add to unique list if not exactly equal in value to any existing list member
        for i in range( 1, len( time_point_list ) ):
            t_i = time_point_list[ i ]
            if all( map( lambda x: not is_strictly_equal( t_i, x ), unique_value_time_point_lst ) ):
                unique_value_time_point_lst.append( t_i )
        return unique_value_time_point_lst

    # returns list of time points that may be the next time point
    def get_potential_next_time_points( self, unordered_time_point_lst: List[int] ) -> List[int]:
        # refs
        find_edge = self.find_edge
        t_range = self.t_max - self.t_min
        # there cannot exist an outgoing minimum delta t greater than 0
        max_min_delta_t_dict: Dict[int,int] = { k: -t_range for k in unordered_time_point_lst}
        # iterate over every edge between unordered time points
        for node_i in unordered_time_point_lst:
            for node_j in unordered_time_point_lst:
                if node_i != node_j:
                    edge_ij = find_edge( node_i, node_j )
                    # only care about existing edges
                    if edge_ij is None:
                        continue
                    # if any m
                    max_min_delta_t_dict[ node_i ] = max(
                            max_min_delta_t_dict[ node_i ], edge_ij[ 2 ][ "min_delta_t" ],
                    )
        candidate_time_point_lst = [*filter(lambda x: max_min_delta_t_dict[x] <= 0, unordered_time_point_lst)]
        candidate_time_point_lst.sort( key=lambda x: max_min_delta_t_dict[ x ] )
        return candidate_time_point_lst

    # get offset bounds for going from t_0 to t_1
    def get_offset_bounds(self, t_0: int, t_1: int) -> Optional[ Tuple[ int, int ] ]:
        if t_0 == t_1:
            return (0, 0)
        edge_01: Optional[ NetEdgeInput ] = self.find_edge( t_0, t_1 )
        if edge_01 is None:
            return None
        else:
            return (-edge_01[ 2 ][ "max_delta_t" ], -edge_01[ 2 ][ "min_delta_t" ])



    # takes list of temporal constraints (TIPyHOPPER format) and attempts to sequential apply them
    # if a failure occurs for any constraint, restores minimal STN to state prior
    # to operations
    # returns tuple (success_flag, node_add_lst, edge_add_lst, edge_remove_lst)
    # on success the constraints are also added to constraint_lst
    # parameters:
    #   new_edge_lst: constraints to add, as (time point, comparison, time point, offset)
    # assumptions: none
    # limitations: raises ValueError if the offset of a constraint exceeds the range
    #   a constraint between a time point and itself is not an error, so it does not point out mistakes in a method
    #   undoing with restore_graph does not shorten constraint_lst, call forget_newest_constraints as well
    def add_temporal_constraints_from(self, new_edge_lst: List[TemporalConstraint]
                                      ) -> Tuple[bool,List[int],List[NetEdgeInput],List[NetEdgeInput]]:
        # local refs
        add_temporal_constraint = self.add_temporal_constraint
        get_formatted_edge = self.get_formatted_edge
        # initialize lists
        lst_node_add_lst: List[int] = []
        lst_edge_add_lst: List[NetEdgeInput] = []
        lst_edge_remove_lst: List[NetEdgeInput] = []
        # iterate over constraints
        # print( new_edge_lst )
        # print( [ *map( get_formatted_edge, new_edge_lst ) ] )
        for new_edge in map(get_formatted_edge, new_edge_lst):
            if new_edge[ 0 ] == new_edge[ 1 ]:
                # a time point is 0 time units away from itself, so this is either always true or cannot be met
                success_flag = new_edge[ 2 ][ "min_delta_t" ] <= 0 <= new_edge[ 2 ][ "max_delta_t" ]
                node_add_lst, edge_add_lst, edge_remove_lst = [ ], [ ], [ ]
            else:
                # apply constraint
                success_flag, node_add_lst, edge_add_lst, edge_remove_lst = add_temporal_constraint( new_edge )
            # path consistent, accumulate lists
            lst_node_add_lst += node_add_lst
            lst_edge_add_lst += edge_add_lst
            lst_edge_remove_lst += edge_remove_lst

            # path inconsistent, restore graph and return
            if not success_flag:
                print( "TEMPORAL NETWORK COULD NOT ADD EDGE" )
                print( new_edge )
                self.restore_graph(lst_node_add_lst, lst_edge_add_lst, lst_edge_remove_lst)
                return (False, [], [], [])
        # constraints that did not tighten anything are kept too, they matter if another one is removed later
        self.constraint_lst.extend( new_edge_lst )
        return (True, lst_node_add_lst, lst_edge_add_lst, lst_edge_remove_lst)

    # update minimal STN with edge
    # returns tuple (success_flag, node_add_lst, edge_add_lst, edge_remove_lst)
    def add_temporal_constraint( self, new_edge: NetEdgeInput
                                 ) -> Tuple[bool,List[int],List[NetEdgeInput],List[NetEdgeInput]]:
        # make local refs
        min_stn: Graph = self.min_stn
        path_consistency = self.path_consistency
        # initialize lists
        node_add_lst: List[int] = []

        # add nodes if new
        edge_nodes = new_edge[:2]
        # check both nodes in edge
        for v_edge in edge_nodes:
            # only care if nodes are not already in graph
            if v_edge not in min_stn.nodes:
                # track nodes and bound them by min and max times
                node_add_lst.append(v_edge)
        # add edge with path consistency
        success_flag, edge_add_lst, edge_remove_lst = path_consistency(new_edge)
        # if failure undo changes and return empty lists
        if not success_flag:
            self.restore_graph(node_add_lst,edge_add_lst,edge_remove_lst)
            return (success_flag, [], [], [])
        return (success_flag, node_add_lst, edge_add_lst, edge_remove_lst)


    # undo changes that were made by adding constraints
    # parameters:
    #   node_add_lst: time points that were added
    #   edge_add_lst: new version of every edge that was changed or added, oldest first
    #   edge_remove_lst: version from before the change of every edge that was changed, oldest first
    # returns: None
    # assumptions: the lists come from add_temporal_constraints_from, for one call or several joined in the same order
    #   nothing was changed since, or everything that was is undone already
    # limitations: does not shorten constraint_lst, call forget_newest_constraints as well
    def restore_graph( self, node_add_lst: List[int], edge_add_lst: List[NetEdgeInput],
                       edge_remove_lst: List[NetEdgeInput] ):
        graph: Graph = self.min_stn
        print( "RESTORE TEMPORAL NETWORK" )
        print( [ *self.min_stn.edges ] )
        print( node_add_lst )
        print( edge_add_lst )
        print( edge_remove_lst )

        # several constraints can change the same edge one after another, and each change is in the lists
        # every change of an edge adds its new version and removes its old one, if there was one
        # so an edge that was added more often than removed did not exist before the first change
        # example: 1 and 2 are not linked, the first constraint adds version a, the second one replaces a by version b
        #   added: a and b, removed: a, so there was no edge before, and a must not be put back
        # example: 1 and 2 are linked by version a, which is replaced by b and then by c
        #   added: b and c, removed: a and b, so a has to be put back
        add_counts: Counter = Counter( edge[ :2 ] for edge in edge_add_lst )
        remove_counts: Counter = Counter( edge[ :2 ] for edge in edge_remove_lst )

        # remove added edges
        graph.remove_edges_from( reversed( edge_add_lst ) )
        # put back the old versions, the oldest one last so that it is the one that stays
        graph.add_edges_from(
                edge for edge in reversed( edge_remove_lst ) if add_counts[ edge[ :2 ] ] <= remove_counts[ edge[ :2 ] ]
        )
        # remove added nodes
        graph.remove_nodes_from( node_add_lst )

        print( [ *self.min_stn.edges ] )
        return

    # add one edge to the minimal STN and tighten all other bounds that follow from it
    #
    # an edge (x, y) holds the smallest and the largest value that x - y can have
    # the network is minimal if these bounds are exact: every value between them really is possible
    # for that, no path may be stricter than the edge it goes around
    # so for all i, j and k, the edge between i and k allows nothing that the path i -> j -> k rules out
    #
    # example: a move from 0 to 1 takes between 2 and 3, one from 1 to 2 takes between 1 and 4
    #   so 1 - 0 is 2 to 3, 2 - 1 is 1 to 4, and therefore 2 - 0 is 3 to 7
    #   now an edge is added that says 2 - 0 is at most 4
    #   2 - 0 becomes 3 to 4, which is the changed edge to follow up
    #   2 - 1 = (2 - 0) - (1 - 0) is then at most 4 - 2 = 2, so it becomes 1 to 2
    #   1 - 0 = (2 - 0) - (2 - 1) is still 2 to 3, so nothing changes there
    #   following up 2 - 1 changes nothing else, so the network is minimal again
    #
    # why the result is right:
    #   nothing possible is ruled out: every new bound follows from two edges that have to hold, or from the time range
    #   so if no value is left for an edge, the new edge really contradicts the network
    #   nothing is missed: before the call no path was stricter than the edge it goes around
    #   that can only change for paths that use a changed edge, and all of those are checked before the function ends
    #   if no path is stricter than the edge it goes around, all bounds are exact (known result for simple temporal
    #   networks by Dechter, Meiri and Pearl, 1991)
    #   it ends, because bounds are integers that only ever get closer together
    #
    # parameters:
    #   new_edge: edge to add, lexicographically ordered as get_formatted_edge returns it
    # returns: tuple (success_flag, edge_add_lst, edge_remove_lst)
    #   success_flag: False if the edge contradicts the network, the caller then has to undo the changes made so far
    #   edge_add_lst: new version of every edge that was changed or added
    #   edge_remove_lst: version from before the call of every edge that was changed
    # assumptions: the network was minimal before, which is the case if it was only changed with this function
    # limitations: does not undo anything itself, use restore_graph
    def path_consistency( self, new_edge: NetEdgeInput
                          ) -> Tuple[ bool, List[ NetEdgeInput ], List[ NetEdgeInput ] ]:
        find_edge = self.find_edge
        min_stn: Graph = self.min_stn

        # STEP 1: put the new edge into the network
        # if there is already an edge between the same time points, both have to hold
        existing_edge: Optional[ NetEdgeInput ] = find_edge( *new_edge[ :2 ] )
        updated_edge: Optional[ NetEdgeInput ] = new_edge
        if existing_edge is not None:
            updated_edge = self.intersect_edges( new_edge, existing_edge )
            # the new edge is no stricter than the existing one, so nothing changes
            if updated_edge == existing_edge:
                return (True, [ ], [ ])
            # the edges contradict each other, and nothing was changed yet that would have to be undone
            if updated_edge is None:
                return (False, [ ], [ ])
        # replaces the bounds if there is an edge already
        min_stn.add_edges_from( [ updated_edge ] )

        # version from before the call of every edge that was changed, None if there was none
        # an edge can change more than once, but only the first version is needed to undo everything
        old_edges: Dict[ Tuple[ int, int ], Optional[ NetEdgeInput ] ] = { updated_edge[ :2 ]: existing_edge }

        # STEP 2: follow up every edge that changed, until no path is stricter than the edge it goes around
        # edges that changed and were not followed up yet, as lexicographically ordered pairs of time points
        # the order does not matter for the result, only for how many edges change more than once
        changed_pairs: List[ Tuple[ int, int ] ] = [ updated_edge[ :2 ] ]
        success_flag: bool = True

        while changed_pairs and success_flag:
            # if this edge changes again later, it is put back into the list and followed up again
            pair: Tuple[ int, int ] = changed_pairs.pop()

            # the changed edge is the first step of a path to a third time point k, and it can be walked both ways
            # for the pair (x, y) these are the paths x -> y -> k and y -> x -> k
            # paths that have the changed edge as their last step are the same ones backwards, so they are covered too
            for i, j in (pair, pair[ ::-1 ]):
                # stays the same during the loop over k, which only changes edges between i and k
                edge_ij: NetEdgeInput = find_edge( i, j )

                # only time points linked to j can be reached over j
                for k in [ *min_stn.neighbors( j ) ]:
                    # the way back to i is not a path to a third time point
                    if k == i:
                        continue

                    # compare the path i -> j -> k with the edge it goes around, which is the one between i and k
                    # there is no such edge yet if the new edge has just joined two separate parts of the network
                    edge_ik: Optional[ NetEdgeInput ] = find_edge( i, k )
                    # what is left for i - k if the path and the edge both have to hold
                    # without an edge, only the path has to hold
                    updated_edge_ik: Optional[ NetEdgeInput ] = self.consistency_check(
                            edge_ij, find_edge( j, k ), edge_ik,
                    )

                    # case 1: the path rules out nothing that the edge still allows, so the edge stays as it is
                    if updated_edge_ik == edge_ik and edge_ik is not None:
                        continue

                    # case 2: no value is left for i - k, so the new edge contradicts the network
                    # without an edge between them, this shows in bounds that are the wrong way around
                    # following up such bounds should fail as well, so checking them here only saves time
                    if updated_edge_ik is None or (
                            updated_edge_ik[ 2 ][ "max_delta_t" ] < updated_edge_ik[ 2 ][ "min_delta_t" ]):
                        success_flag = False
                        break

                    # case 3: the path is stricter, or there was no edge, so the result becomes the edge between i and k
                    # edges are stored with the smaller label first
                    standardized_edge: NetEdgeInput = self.standardize_edge( updated_edge_ik )
                    min_stn.add_edges_from( [ standardized_edge ] )
                    changed_pair: Tuple[ int, int ] = standardized_edge[ :2 ]
                    # remember the version from before the call, unless this edge has already changed during it
                    if changed_pair not in old_edges:
                        old_edges[ changed_pair ] = None if edge_ik is None else self.standardize_edge( edge_ik )
                    # this edge can now make other paths stricter, so it has to be followed up as well
                    # if it is still waiting in the list, it will be followed up with its newest bounds anyway
                    if changed_pair not in changed_pairs:
                        changed_pairs.append( changed_pair )

                # the break above only leaves the loop over k, this one leaves the loop over both directions
                # the while loop then ends because of success_flag
                if not success_flag:
                    break

        # STEP 3: report what changed, so that it can be undone with restore_graph
        # this is also needed after a failure, because some edges have already been changed by then
        edge_add_lst: List[ NetEdgeInput ] = [ find_edge( *x ) for x in old_edges ]
        # edges that did not exist before have no old version to put back
        edge_remove_lst: List[ NetEdgeInput ] = [ x for x in old_edges.values() if x is not None ]
        return (success_flag, edge_add_lst, edge_remove_lst)

    # look up what is known about the difference between two time points
    # edges are stored for one direction only, the smaller label first, so the bounds are turned around if needed
    # example: if 1 - 2 is between -5 and -3, then 2 - 1 is between 3 and 5
    # parameters:
    #   node_0: first time point
    #   node_1: second time point
    # returns: edge (node_0, node_1, bounds of node_0 - node_1), None if the time points are not linked
    # assumptions: none
    # limitations: the bounds are a copy, changing them does not change the network
    def find_edge( self, node_0: int, node_1: int ) -> Union[NetEdgeInput,None]:
        min_stn = self.min_stn
        # see if edge exists
        if min_stn.has_edge( node_0, node_1 ):
            # flip edge if node_0 and node_1 not in lexicographic order
            edge_dict_old = min_stn.get_edge_data( node_0, node_1 )
            if node_1 < node_0:
                edge_dict_new = {
                    "min_delta_t": -edge_dict_old["max_delta_t"],
                    "max_delta_t": -edge_dict_old["min_delta_t"]
                }
            else:
                edge_dict_new = dict( edge_dict_old )
        else:
            return None
        return (node_0, node_1, edge_dict_new)

    # work out what is left for i - k, if both the path over j and the edge between i and k have to hold
    # parameters:
    #   edge_ij: edge from i to j, first half of the path
    #   edge_jk: edge from j to k, second half of the path
    #   edge_ik: what is known about i - k so far, None if i and k are not linked yet
    # returns: edge from i to k with the bounds that are left, None if the path and edge_ik contradict each other
    # assumptions: none
    # limitations: if edge_ik is None, a contradiction with the time range is not reported as None
    #   the smallest value of the returned edge is then larger than its largest value
    def consistency_check( self, edge_ij: NetEdgeInput, edge_jk: NetEdgeInput, edge_ik: Union[NetEdgeInput,None]
                           ) -> Union[None,NetEdgeInput]:
        composed_edge = self.compose_edges(edge_ij,edge_jk)
        # if third edge exists, return intersection, else return composed edge
        if edge_ik is not None:
            intersected_edge = self.intersect_edges(composed_edge,edge_ik)
        else:
            intersected_edge = composed_edge
        return intersected_edge

    # work out what a path over j says about the difference between i and k
    # since i - k = (i - j) + (j - k), the smallest values add up, and so do the largest ones
    # example: if i - j is between 2 and 3, and j - k is between 1 and 4, then i - k is between 3 and 7
    # parameters:
    #   edge_ij: edge from i to j
    #   edge_jk: edge from j to k
    # returns: edge from i to k, limited to the time range because no two time points can be further apart
    # assumptions: none
    # limitations: raises ValueError if the edges do not share j
    #   if the path alone is longer than the range, the smallest value is larger than the largest one
    def compose_edges( self, edge_ij: NetEdgeInput, edge_jk: NetEdgeInput ) -> NetEdgeInput:
        t_range = self.t_max - self.t_min
        # can only compose edges if they are connected as such
        if edge_ij[ 1 ] != edge_jk[ 0 ]:
            raise ValueError(str(edge_ij) + " and " + str(edge_jk) + "do not share middle vertex")
        edge_ik_dict = {
            "min_delta_t": max(edge_ij[ 2 ][ "min_delta_t" ] + edge_jk[ 2 ][ "min_delta_t" ], -t_range),
            "max_delta_t": min(edge_ij[ 2 ][ "max_delta_t" ] + edge_jk[ 2 ][ "max_delta_t" ], t_range),
        }
        return (edge_ij[ 0 ], edge_jk[ 1 ], edge_ik_dict)

    # work out which differences two edges between the same time points both allow
    # example: between 2 and 6, and between 4 and 9, leaves between 4 and 6
    # parameters:
    #   edge: first edge
    #   edge_prime: second edge, between the same time points in the same direction
    # returns: edge with the larger of the smallest values and the smaller of the largest ones
    #   None if the edges have no value in common
    # assumptions: the second time point is the same in both edges
    # limitations: raises ValueError if the first time point differs
    def intersect_edges( self, edge: NetEdgeInput, edge_prime: NetEdgeInput ) -> Union[NetEdgeInput,None]:
        # can only intersect edges between the same nodes
        if edge[ 0 ] != edge_prime[ 0 ]:
            raise ValueError(str(edge[:2]) + " and " + str(edge_prime[:2]) + " must be equal")
        edge_dict = {
            "min_delta_t": max( edge[ 2 ][ "min_delta_t" ], edge_prime[ 2 ][ "min_delta_t" ] ),
            "max_delta_t": min( edge[ 2 ][ "max_delta_t" ], edge_prime[ 2 ][ "max_delta_t" ] ),
        }
        if edge_dict["max_delta_t"] < edge_dict["min_delta_t"]:
            return None
        return (edge[ 0 ], edge[ 1 ], edge_dict)

    # convert TIPyHOPPPER edge into form readable by networkx
    def get_formatted_edge( self, t_con: TemporalConstraint ) -> NetEdgeInput:
        tp_0, t_op, tp_1, val = t_con
        # deal with exclusive bounds (shift by 1 in direction of operator)
        if "=" not in t_op:
            if t_op == "<":
                val -= 1
            elif t_op == ">":
                val += 1
            else:
                raise ValueError( str( t_op ) + " is not a valid time point comparison operator" )
            t_op = t_op + "="
        # use range as place holder for inf
        t_min = self.t_min
        t_max = self.t_max
        t_range = t_max - t_min
        if abs(val) > abs(t_range):
            raise ValueError( str(t_con) + " is always larger than range")
        edge_dict = dict()
        if t_op == "<=":
            edge_dict.update( { "min_delta_t": -t_range, "max_delta_t": val } )
        elif t_op == "==":
            edge_dict.update( { "min_delta_t": val, "max_delta_t": val } )
        elif t_op == ">=":
            edge_dict.update( { "min_delta_t": val, "max_delta_t": t_range } )
        # lexicographically order edge
        return self.standardize_edge( ( tp_0, tp_1, edge_dict ) )

    # orients edge lexicographically
    def standardize_edge( self, edge: NetEdgeInput ):
        node_0, node_1, edge_dict = edge
        if node_0 < node_1:
            return edge
        else:
            edge_dict = {
                "min_delta_t": -edge_dict[ "max_delta_t" ],
                "max_delta_t": -edge_dict[ "min_delta_t" ]
            }
            return (node_1, node_0, edge_dict)

    # get n time point labels that have not been used
    def get_n_new_time_point_labels(self, n: int) -> List[ int ]:
        last_time_point_label = self.last_time_point_label + n + 1
        new_time_point_label_lst = [
            *range(
                    self.last_time_point_label + 1,
                    last_time_point_label,
            ),
        ]
        self.last_time_point_label = last_time_point_label
        return new_time_point_label_lst
"""
Author(s): Paul Zaidins
Repository: https://github.com/pzaidins2/IPyHOPPER.git
Organization: University of Maryland at College Park
"""
