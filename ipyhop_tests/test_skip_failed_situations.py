#!/usr/bin/env python
"""
File Description: small domains in which skipping a situation that only looks like a failed one would lose the plan
"""
from typing import Callable, Dict, List, Optional, Tuple

from ipyhop import IPyHOP, TemporalNetwork
from ipyhop.chronicle import ChronicleInterface, ReferenceChronicle, ValueChronicle
from ipyhop.temporal_actions import TemporalActions
from ipyhop.temporal_methods import TemporalMethods

CI = ChronicleInterface()


# smallest classes that implement the chronicle protocols
class SmallReferenceChronicle( ReferenceChronicle ):
    def __init__( self, changes, t_ordered, t_unordered, persistences ):
        super().__init__( changes, t_ordered, t_unordered, persistences )
        # plan() prints the name of the state
        self.__name__ = "small"


class SmallValueChronicle( ValueChronicle ):
    def __init__( self, changes, persistences, temporal_network, domain_objects ):
        super().__init__( changes, persistences, temporal_network, domain_objects )


# action that takes one time unit and makes one fact true at its end
# parameters:
#   name: name of the action
#   fact: predicate that is true at the end, all facts in these domains have no arguments
# returns: the action, which is called with both chronicles and its labels (start, end)
# assumptions: none
# limitations: none
def make_action( name: str, fact: str ) -> Callable:
    def action( reference_chronicle, value_chronicle, time_points ):
        t_s, t_e = time_points
        change_lst = [ (t_e, fact, True) ]
        new_reference, restoration_tup = reference_chronicle.copy(), ([ ], [ ], [ ])
        if CI.update_chronicle(
                new_reference, value_chronicle, change_lst, [ ], [ (t_e, "==", t_s, 1) ],
                temporal_restoration_tup=restoration_tup,
        ):
            return (new_reference, restoration_tup), [ ("TSA", t_e, change_lst) ]

    action.__name__ = name
    return action


# method that starts actions now, all at the same time
# parameters:
#   *names: names of the actions
# returns: the method
# assumptions: every action takes one time unit
# limitations: none
def make_method( *names: str ) -> Callable:
    def method( reference_chronicle, value_chronicle, goal ):
        t_s, t_e = CI.get_n_new_time_point_labels( value_chronicle, 2 )
        new_reference, restoration_tup = reference_chronicle.copy(), ([ ], [ ], [ ])
        t_now = reference_chronicle.t_ordered[ -1 ]
        constraint_lst = [ (t_s, "==", t_now, 0), (t_e, "==", t_s, 1), (t_e, "<=", goal[ 0 ], 0) ]
        if CI.update_chronicle(
                new_reference, value_chronicle, [ ], [ ], constraint_lst, temporal_restoration_tup=restoration_tup,
        ):
            yield (new_reference, restoration_tup), [ (x, (t_s, t_e)) for x in names ]

    return method


# plan for goals that are all due one time unit after the start, so every action has to start right away
# parameters:
#   actions: action functions
#   methods: list of methods for each predicate that has any
#   true_facts: predicates that are true at the start, every other one is False
#   goals: predicates that have to be true at the end, in the order of the input
# returns: names of the actions in the plan, None if there is no plan
# assumptions: none
# limitations: facts have no arguments
def plan_names( actions: List, methods: Dict[ str, List ], true_facts: List[ str ], goals: List[ str ]
                ) -> Optional[ List[ str ] ]:
    temporal_actions, temporal_methods = TemporalActions(), TemporalMethods()
    temporal_actions.declare_temporal_actions( actions )
    for predicate, method_lst in methods.items():
        temporal_methods.declare_temporal_goal_methods( predicate, method_lst )
    stn = TemporalNetwork( 0, 10 )
    t_s, t_g = stn.get_n_new_time_point_labels( 2 )
    stn.add_temporal_constraints_from( [ (t_g, "==", t_s, 1) ] )
    predicates = sorted( { *methods, *true_facts, *goals } )
    reference_chronicle, value_chronicle = CI.make_chronicle_pair(
            SmallReferenceChronicle, SmallValueChronicle, [ t_s ], [ t_g ],
            { x: [ (t_s, x, True) ] if x in true_facts else [ ] for x in predicates }, { x: [ ] for x in predicates },
            stn, { },
    )
    planner = IPyHOP( temporal_methods, temporal_actions )
    plan = planner.plan( reference_chronicle, [ (t_g, x, True) for x in goals ], value_chronicle=value_chronicle )
    return None if plan is None else sorted( x[ 0 ] for x in plan )


# a finished action matters, because an exact copy of it is not allowed
# "first" can be reached with work or rest, which have the same effect, and "second" needs work at the same time
# after work it fails, and after rest everything except the finished action is the same, but there it is possible
# parameters: none
# returns: None
# assumptions: none
# limitations: none
def test_skip_finished_action_matters():
    actions = [ make_action( *x ) for x in (("work", "first"), ("rest", "first"), ("extra", "second")) ]
    methods = {
        "first": [ make_method( "work" ), make_method( "rest" ) ],
        "second": [ make_method( "work", "extra" ) ],
    }
    assert plan_names( actions, methods, [ ], [ "first", "second" ] ) == [ "extra", "rest", "work" ]


# the node before matters, because a goal that only repeats it cannot be selected next
# "door" is refined to the same goal again, with the promise that "light" stays true, and only then it can be opened
# if "lamp" is done before "door", the repeated goal comes right after its parent and is blocked, so this order fails
# if "lamp" is done in between, everything except the node before is the same, but there it is possible
# parameters: none
# returns: None
# assumptions: none
# limitations: none
def test_skip_node_before_matters():
    def is_prepared( reference_chronicle ) -> bool:
        return reference_chronicle.persistences[ "light" ] > 0

    def prepare( reference_chronicle, value_chronicle, goal ):
        if is_prepared( reference_chronicle ):
            return
        new_reference, restoration_tup = reference_chronicle.copy(), ([ ], [ ], [ ])
        if CI.update_chronicle(
                new_reference, value_chronicle, [ ], [ (goal[ 0 ], goal[ 0 ], "light", True) ], [ ],
                temporal_restoration_tup=restoration_tup,
        ):
            yield (new_reference, restoration_tup), [ goal ]

    open_now = make_method( "open" )

    def open_prepared( reference_chronicle, value_chronicle, goal ):
        if is_prepared( reference_chronicle ):
            yield from open_now( reference_chronicle, value_chronicle, goal )

    actions = [ make_action( "open", "door" ) ]
    methods = { "door": [ prepare, open_prepared ], "lamp": [ make_method() ], "light": [ make_method() ] }
    assert plan_names( actions, methods, [ "lamp", "light" ], [ "lamp", "door" ] ) == [ "open" ]


"""
Author(s): Paul Zaidins
Repository: https://github.com/pzaidins2/IPyHOPPER.git
Organization: University of Maryland at College Park
"""
