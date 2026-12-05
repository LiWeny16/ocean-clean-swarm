export const viewport = 240;
export const eyeStroke = 22;
export const transitionMs = 320;
export const easing = [0.42, 0, 0.58, 1];
export const red = 0xea2200;

// The heart, tear, and Z use the last three channels of each pose as their opacity.
export const accents = [
  { stroke: 6, points: [120, 190, 106, 177, 105, 169, 112, 164, 120, 170, 128, 164, 135, 169, 134, 177, 120, 190] },
  { stroke: 8, points: [75, 162, 72, 171, 72, 179] },
  { stroke: 5, points: [169, 77, 186, 77, 169, 92, 186, 92] },
];

// Eye strokes are three points each. All poses have matching channels so any
// two can morph, including when a new reaction interrupts the current one.
const pose = (left, right, { heart = 0, tear = 0, z = 0 } = {}) => [
  ...left, ...right, heart, tear, z,
];

function shift(pose, x, y) {
  return [...pose.slice(0, 12).map((point, index) => point + (index % 2 === 0 ? x : y)), ...pose.slice(12)];
}

const open = pose([78, 88, 78, 120, 78, 152], [165, 88, 130, 120, 165, 152]);
const blink = pose([67, 120, 78, 122, 89, 120], [167, 120, 146, 123, 130, 120]);
const smile = pose([56, 131, 77, 109, 98, 131], [128, 131, 150, 109, 172, 131]);
const squint = pose([55, 126, 78, 114, 101, 126], [128, 126, 151, 114, 174, 126]);
const frown = pose([57, 109, 77, 128, 97, 116], [129, 116, 151, 128, 173, 109]);
const focused = pose([70, 93, 77, 117, 83, 145], [171, 98, 131, 115, 162, 141]);
const wide = pose([78, 76, 78, 118, 78, 160], [173, 77, 125, 118, 173, 160]);
const closed = pose([54, 124, 76, 129, 99, 124], [128, 124, 151, 129, 173, 124]);

// A clip always returns to its starting pose. Times are in milliseconds.
function loop(color, start, changes, duration) {
  return { color, frames: [[0, start], ...changes, [duration, start]] };
}

export const expressions = {
  neutral: loop(red, open, [
    [1040, shift(open, -8, -3)], [1750, shift(open, -8, -3)],
    [2900, shift(open, 8, 1)], [4010, shift(open, 3, -2)],
    [5208, open], [5348, blink],
  ], 5600),
  happy: loop(red, smile, [
    [400, shift(smile, 0, -7)], [880, shift(smile, 0, -3)], [1260, squint],
  ], 2100),
  laughing: loop(0xf03912, squint, [
    [180, shift(smile, 0, -13)], [365, shift(squint, 0, 5)],
    [550, shift(smile, 0, -11)], [750, shift(squint, 0, 2)],
    [1090, smile],
  ], 1850),
  funny: loop(red, pose([62, 86, 81, 113, 91, 143], [172, 96, 133, 125, 157, 153]), [
    [350, pose([57, 118, 78, 108, 96, 127], [174, 116, 148, 129, 125, 121])],
    [560, shift(smile, 5, -5)], [920, shift(open, 3, 1)],
  ], 1580),
  sad: loop(0xbc301a, frown, [
    [790, shift(frown, -3, 9)], [1700, shift(closed, -3, 10)], [2470, shift(frown, 0, 6)],
  ], 3300),
  angry: loop(0xb80000, pose([57, 96, 83, 115, 92, 139], [174, 91, 130, 111, 147, 145]), [
    [320, pose([56, 103, 82, 121, 92, 135], [175, 101, 129, 119, 150, 139])],
    [760, shift(focused, 0, 3)], [1270, shift(focused, -2, 2)],
  ], 1760),
  crying: loop(0xbd301d, pose([56, 110, 75, 134, 94, 117], [131, 117, 151, 134, 171, 110]), [
    [450, pose([56, 117, 75, 135, 94, 120], [131, 120, 151, 135, 171, 117], { tear: 100 })],
    [840, pose([55, 112, 76, 135, 98, 120], [131, 120, 153, 135, 174, 112], { tear: 88 })],
    [1270, pose([56, 115, 75, 132, 94, 116], [131, 116, 151, 132, 171, 115], { tear: 15 })],
  ], 2070),
  loving: loop(0xf13318, pose([58, 124, 78, 107, 98, 124], [130, 124, 150, 107, 171, 124], { heart: 80 }), [
    [430, pose([56, 117, 78, 98, 100, 117], [128, 117, 150, 98, 173, 117], { heart: 100 })],
    [940, pose([58, 127, 78, 110, 98, 127], [130, 127, 150, 110, 171, 127], { heart: 55 })],
  ], 1640),
  embarrassed: loop(0xe34e19, pose([75, 105, 77, 124, 82, 143], [164, 102, 132, 128, 159, 147]), [
    [480, shift(blink, -7, 5)], [860, shift(open, -8, 6)], [1630, shift(open, -7, 7)],
  ], 2440),
  surprised: loop(red, wide, [
    [260, shift(wide, 0, -7)], [750, shift(open, 0, -4)], [1590, open],
  ], 2330),
  shocked: loop(0xb80000, shift(wide, 0, -4), [
    [240, shift(wide, 0, -10)], [540, shift(wide, -3, 0)], [920, shift(wide, 3, -3)],
  ], 1500),
  thinking: loop(red, pose([87, 92, 86, 118, 82, 143], [178, 97, 140, 113, 165, 138]), [
    [600, shift(open, 13, -13)], [1580, shift(open, 13, -13)],
    [2000, shift(blink, 13, -10)], [2280, shift(open, 8, -6)],
  ], 3100),
  winking: loop(red, open, [
    [270, pose([78, 88, 78, 118, 78, 148], [173, 121, 150, 111, 129, 122])],
    [560, pose([78, 86, 78, 116, 78, 147], [173, 121, 150, 111, 129, 122])],
    [900, open],
  ], 2760),
  cool: loop(red, focused, [
    [670, shift(focused, 10, -3)], [1310, shift(focused, 10, -3)],
    [2410, shift(focused, -5, 1)], [3260, focused], [3390, blink],
  ], 3680),
  relaxed: loop(0xd1331c, closed, [
    [1020, shift(closed, 0, 6)], [1890, shift(squint, 0, 6)], [2490, shift(closed, 0, 2)],
  ], 3200),
  delicious: loop(red, shift(squint, 0, 2), [
    [400, shift(smile, 2, -4)], [880, shift(squint, -4, 8)],
    [1420, shift(squint, 4, 8)],
  ], 2090),
  kissy: loop(0xe53123, pose([75, 94, 77, 120, 79, 143], [166, 124, 151, 114, 132, 125], { heart: 65 }), [
    [330, pose([63, 121, 77, 113, 92, 121], [167, 121, 151, 112, 132, 122], { heart: 100 })],
    [750, pose([67, 121, 78, 114, 92, 123], [164, 119, 151, 112, 134, 124], { heart: 38 })],
  ], 1510),
  confident: loop(red, pose([61, 101, 79, 115, 87, 143], [172, 88, 136, 115, 158, 137]), [
    [490, pose([59, 109, 79, 125, 97, 122], [172, 86, 135, 113, 160, 137])],
    [1000, shift(focused, 5, -3)], [1730, shift(focused, 3, -1)],
  ], 2340),
  sleepy: loop(0xb92e1a, pose([54, 128, 76, 134, 99, 128], [128, 128, 151, 134, 173, 128], { z: 25 }), [
    [1210, pose([54, 133, 76, 138, 99, 133], [128, 133, 151, 138, 173, 133], { z: 92 })],
    [2520, pose([54, 130, 76, 136, 99, 130], [128, 130, 151, 136, 173, 130], { z: 12 })],
  ], 3780),
  silly: loop(red, pose([66, 94, 71, 122, 85, 147], [176, 96, 132, 114, 171, 142]), [
    [330, pose([62, 121, 81, 110, 100, 129], [167, 82, 136, 119, 174, 150])],
    [660, pose([73, 83, 79, 116, 85, 151], [170, 122, 148, 115, 128, 130])],
    [1070, shift(smile, 0, -6)],
  ], 1650),
  confused: loop(red, pose([74, 79, 76, 113, 86, 150], [170, 109, 136, 132, 159, 151]), [
    [540, pose([62, 108, 82, 126, 96, 142], [166, 82, 138, 113, 175, 148])],
    [1240, pose([66, 102, 81, 116, 92, 141], [171, 88, 135, 120, 171, 150])],
  ], 2100),
};
