---
title: "What are you waiting for?"
author: "Kasper Munch"
date: "2022-11-01"
categories: [popular science]
image: "thumbnail.jpg"
---

![](stream.jpg){.float-end .ms-4 .mb-3 style="max-width: 40%;"}

Imagine standing on the bank of a stream, trying to spot a sequence of stepping stones that will take you to the other side without getting your feet wet. In your imagination, you draw lines between stepping stones close enough to jump between. The connected stones create a network of many alternative paths connecting the two banks. Standing on one stone with more than one other stone to jump to, you probably prefer some over others, and you will tend to linger for longer if the next jump seems demanding. Having assessed the difficulty of jumps in a network of connected stones, you will know roughly how long the crossing is expected to take. What you just made in your head is called a phase-type distribution.

Phase-type distributions describe the time it takes to proceed through a series of connected states until whatever state constitutes the end. This applies to a vast range of situations, as you can probably imagine. For example, phase-type distributions describe everything from stream crossings to the patterns of relatedness among DNA sequences. The properties of phase-type distributions are well described using matrix algebra. However, their practical use has been limited because matrix computations are too slow to cope with many transient states. In other words, if the number of states is large, it takes so long to compute the expected time that no one cares to try.

In the paper published today in [Statistics and Computing](https://link.springer.com/article/10.1007/s11222-022-10174-3), we present a set of algorithms that treat phase-type distributions as a network or graph just like the stepping stone example. This lets us compute many phase-type distributions orders of magnitude faster than before, greatly expanding their use. Whatever it is you are waiting for, chances are that the wait is phase-type distributed. Now it can be computed while you wait.
