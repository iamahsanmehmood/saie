# tests/ruby/test_units.rb — millimetres everywhere, openings kept on their wall, one undo
# step per command.
#
# Runs without SketchUp: the few classes the plugin needs are stood in for below.
#   ruby tests/ruby/test_units.rb

module Geom
  class Triple
    attr_reader :to_a

    def initialize(x = 0, y = 0, z = 0)
      @to_a = [x, y, z]
    end
  end

  class Vector3d < Triple; end

  class Point3d < Triple
    def offset(vector)
      Point3d.new(*to_a.zip(vector.to_a).map(&:sum))
    end

    def vector_to(point)
      Vector3d.new(*point.to_a.zip(to_a).map { |a, b| a - b })
    end
  end
end

module Sketchup
  class Camera
    attr_reader :eye, :target, :up
    attr_accessor :fov
    attr_writer :perspective

    def initialize(eye, target, up)
      @eye, @target, @up, @perspective, @fov = eye, target, up, true, 35.0
    end

    def perspective?
      @perspective
    end
  end

  View = Struct.new(:camera)
  Dimension = Struct.new(:entityID, :start, :end, :offset)

  class Entities
    attr_reader :added

    def add_dimension_linear(from, to, offset)
      @added = Dimension.new(1, from, to, offset)
    end
  end

  Model = Struct.new(:active_view, :active_entities)

  def self.active_model
    @active_model ||= Model.new(
      View.new(Camera.new(Geom::Point3d.new(10, 0, 0), Geom::Point3d.new, Geom::Vector3d.new(0, 0, 1))),
      Entities.new
    )
  end
end

module SUMCPBridge
  module AI_ID
    def self.set(_entity, _id); end
  end
end

ops = File.expand_path('../../ruby_plugin/su_mcp_bridge/ops', __dir__)
load File.join(ops, 'view_control.rb')
load File.join(ops, 'dimension.rb')

$failed = 0
def check(what, got, expected)
  numbers = [got, expected].all? { |v| v.is_a?(Array) && v.flatten.all?(Numeric) }
  same = if numbers
           got.flatten.size == expected.flatten.size &&
             got.flatten.zip(expected.flatten).all? { |a, b| (a - b).abs < 1e-6 }
         else
           got == expected
         end
  return if same

  $failed += 1
  puts "FAILED #{what}: got #{got.inspect}, expected #{expected.inspect}"
end

view = SUMCPBridge::Ops::ViewControl
model = Sketchup.active_model
camera = -> { model.active_view.camera }

reply = view.set_camera('eye' => [2540, -254, 25.4], 'target' => [0, 0, 508], 'fov' => 50)
check 'set_camera in SketchUp', [camera.call.eye.to_a, camera.call.target.to_a], [[100, -10, 1], [0, 0, 20]]
check 'set_camera reply', [reply['eye'], reply['target']], [[2540, -254, 25.4], [0, 0, 508]]
check 'up is a direction', camera.call.up.to_a, [0, 0, 1]

reply = view.get_camera({})
check 'get_camera', [reply['eye'], reply['target'], reply['fov']], [[2540, -254, 25.4], [0, 0, 508], 50]
view.set_camera(reply)
check 'get_camera goes back in', camera.call.eye.to_a, [100, -10, 1]

reply = view.pan('dx' => 254, 'dz' => -25.4)
check 'pan', [camera.call.eye.to_a, camera.call.target.to_a], [[110, -10, 0], [10, 0, 19]]
check 'pan reply', reply['delta'], [254, 0, -25.4]

view.set_camera('fov' => 40)
check 'a value left out stays', camera.call.eye.to_a, [110, -10, 0]

# --- A camera placed without 'up' stands level, whatever the last view was ---
view.set_camera('up' => [0.5, 0, 0.8])
check 'up as given', camera.call.up.to_a, [0.5, 0, 0.8]
view.set_camera('fov' => 45)
check 'up stays when the camera stays', camera.call.up.to_a, [0.5, 0, 0.8]
view.set_camera('eye' => [2794, -254, 0])
check 'a new eye is level', [camera.call.up.to_a, [camera.call.fov]], [[0, 0, 1], [45]]
view.set_camera('eye' => [0, 0, 9000], 'target' => [0, 0, 0])
check 'straight down has north up', camera.call.up.to_a, [0, 1, 0]
view.set_camera('target' => [0, 100, 0])
check 'almost straight down is level', camera.call.up.to_a, [0, 0, 1]
view.set_camera('perspective' => false)
view.set_camera('eye' => [2794, -254, 0], 'target' => [254, 0, 482.6])
check 'a parallel view stays parallel', camera.call.perspective?, false
view.set_camera('perspective' => true)

reply = view.orbit({})
check 'orbit reply', [reply['eye'], reply['target']], [[2794, -254, 0], [254, 0, 482.6]]

dimension = SUMCPBridge::Ops::Dimension
dimension.create('ai_id' => 'D', 'start_pt' => [0, 0, 0], 'end_pt' => [6096, 0, 0], 'offset_vector' => [0, -508, 0])
made = model.active_entities.added
check 'dimension', [made.start.to_a, made.end.to_a, made.offset.to_a], [[0, 0, 0], [240, 0, 0], [0, -20, 0]]
dimension.create('start_pt' => [0, 0, 0], 'end_pt' => [2540, 0, 0])
check 'dimension without offset', model.active_entities.added.offset.to_a, [0, 0, 250 / 25.4]

# --- The values kept on a wall, one undo step per command, where a wall starts -------
load File.join(ops, '..', 'spec.rb')
load File.join(ops, '..', 'undo.rb')
load File.join(ops, 'wall.rb')
load File.join(ops, 'opening.rb')

# Like SketchUp: an attribute holds no Hash, it comes back as nil.
class Wall
  Box = Struct.new(:min, :max)
  Corner = Struct.new(:x, :y, :z)
  attr_accessor :bounds

  def set_attribute(_dict, key, value)
    (@kept ||= {})[key] = value.is_a?(Array) ? value.map { |v| plain(v) } : plain(value)
  end

  def get_attribute(_dict, key)
    (@kept ||= {})[key]
  end

  private

  def plain(value)
    value.is_a?(Hash) ? nil : value
  end
end

spec = SUMCPBridge::Spec
wall = Wall.new
check 'no openings', spec.openings(wall), []
spec.write(wall, 'openings_spec', [{ 'ai_id' => 'DOOR' }, { 'ai_id' => 'WIN' }])
check 'openings are kept', spec.openings(wall), [{ 'ai_id' => 'DOOR' }, { 'ai_id' => 'WIN' }]
wall.set_attribute('su_mcp_bridge', 'openings_spec', [{ 'ai_id' => 'OLD' }])
check 'openings of an older plugin', spec.openings(wall), []

# build_live: replaced where it is, never over work done by hand.
load File.join(ops, 'live_build.rb')
Copy = Struct.new(:definition, :notes, :locked) do
  def get_attribute(_dict, key) = notes[key]
  def locked? = locked
end
Part = Struct.new(:guid)
live = SUMCPBridge::Ops::LiveBuild
built = ->(guid, type = 'live_build', locked = false) { Copy.new(Part.new(guid), { 'type' => type, 'built_guid' => 'A' }, locked) }
check 'a first build', live._problem([], 'House', false), nil
check 'an untouched build', live._problem([built.call('A')], 'House', false), nil
check 'changed by hand', live._problem([built.call('A'), built.call('B')], 'House', false)['changed_by_hand'], 1
check 'changed by hand, but asked for', live._problem([built.call('B')], 'House', true), nil
check 'something else has the name', live._problem([built.call('A', 'wall')], 'House', true)['error'].include?('something else'), true
check 'locked', live._problem([built.call('A', 'live_build', true)], 'House', true)['error'].include?('locked'), true
check 'no file', live.put('name' => 'House', 'path' => 'gone.skp')['error'], 'File not found: gone.skp'

# Drawn from right to left: offsets count from x = 8000 mm, also after a door is cut.
spec.write(wall, 'wall_spec', 'centerline' => [[8000, 0], [0, 0]], 'thickness_mm' => 200, 'height_mm' => 2800)
wall.bounds = Wall::Box.new(Wall::Corner.new(0, -100 / 25.4, 0), Wall::Corner.new(8000 / 25.4, 100 / 25.4, 2800 / 25.4))
frame = SUMCPBridge::Ops::Opening._frame_from_spec(wall)
check 'wall starts where it was drawn from', frame[:origin].to_a.map { |v| (v * 25.4).round(3) }, [8000, 100, 0]
check 'wall direction', frame[:x_axis].to_a, [-1, 0, 0]
heights = ->(sill, height) { SUMCPBridge::Ops::Opening._cutter_heights(wall, sill: sill, height: height) }
check 'a window is cut at its exact height', heights.call(30, 40), [30, 70]
check 'a door is cut through the bottom', heights.call(0, 80), [-1, 80]
check 'an opening is cut through the top', heights.call(30, 2800 / 25.4 - 30).last > 2800 / 25.4, true
wall.bounds = Wall::Box.new(Wall::Corner.new(10, 0, 0), Wall::Corner.new(330, 8, 110))
check 'wall moved by hand', SUMCPBridge::Ops::Opening._frame_from_spec(wall), nil

# SketchUp cannot nest operations, so only the outermost start and finish may reach it.
$calls = []
class << Sketchup.active_model
  def start_operation(*_args) = $calls << :start
  def commit_operation = $calls << :commit
  def abort_operation = $calls << :abort
end
# Clearing is one undo step and never writes the user's file.
load File.join(ops, 'capture.rb')
$calls = []
class << Sketchup.active_model
  def modified? = true
  def path = 'house.skp'
  def save = $calls << :save
  def entities = Struct.new(:x) { def clear! = $calls << :clear }.new
end
class << SUMCPBridge::AI_ID
  def reset; end
end
module SUMCPBridge
  module Ops
    module Lifecycle
      def self.auto_save = Sketchup.active_model.save
    end
  end
end
check 'clear_model', SUMCPBridge::Ops::Capture.clear_model({}), { 'status' => 'cleared' }
check 'clear_model does not save', $calls, %i[start clear commit]

# --- Unsaved work is neither written nor lost without being told to -------------------
SUMCPBridge::Logger = Class.new { def self.info(_text); end; def self.error(_text); end } unless defined?(SUMCPBridge::Logger)
module Sketchup
  class << self
    attr_accessor :active_model, :platform
    def open_file(path) = $calls << [:open, File.basename(path)]
    def send_action(name) = $calls << name
    def quit = $calls << :quit
  end
end
module UI
  def self.start_timer(_seconds, _repeat) = yield
end
source = File.read(File.join(ops, 'lifecycle.rb'), encoding: 'UTF-8').sub(/^require_relative.*$/, '')
SUMCPBridge::Ops.send(:remove_const, :Lifecycle)
eval(source)
files = SUMCPBridge::Ops::Lifecycle
# The new model of a SketchUp with an extension that changes every model at once
class OpenModel
  attr_reader :path, :entities
  def initialize(path, parts, changed) = (@path, @entities, @changed = path, Array.new(parts), changed)
  def modified? = @changed
  def definitions = []
  def pages = []
  def materials = Class.new { def self.purge_unused = nil }
  alias layers materials
  alias styles materials
  def close(ignore) = ($calls << [:close, ignore]; Sketchup.active_model = OpenModel.new('', 0, true))
  def save(path = nil) = ($calls << [:save, path && File.basename(path)]; @changed = false; true)
end
before = Sketchup.active_model
try = lambda do |platform, model, command, params = {}|
  $calls = []
  Sketchup.platform = platform
  Sketchup.active_model = OpenModel.new(*model)
  answer = files.send(command, params)
  [answer['status'], $calls]
end
file = { 'path' => __FILE__ }
drop = { 'discard_changes' => true }
changed = ['house.skp', 3, true]
empty = [[:close, true], [:save, 'saie_empty_model.skp']]
check 'new with changes', try.call(:platform_win, changed, :new_file), ['unsaved_changes', []]
check 'open with changes', try.call(:platform_win, changed, :open_file, file), ['unsaved_changes', []]
check 'close with changes', try.call(:platform_win, changed, :close), ['unsaved_changes', []]
check 'a drawing that was never saved', try.call(:platform_win, ['', 3, true], :open_file, file), ['unsaved_changes', []]
check 'an empty new model holds nothing', try.call(:platform_win, ['', 0, true], :open_file, file),
      ['opened', empty + [[:open, 'test_units.rb']]]
check 'no changes', try.call(:platform_win, ['house.skp', 3, false], :open_file, file), ['opened', [[:open, 'test_units.rb']]]
check 'new, changes given up', try.call(:platform_win, changed, :new_file, drop), ['new_file_created', [[:close, true]]]
check 'open, changes given up', try.call(:platform_win, changed, :open_file, file.merge(drop)),
      ['opened', empty + [[:open, 'test_units.rb']]]
check 'close, changes given up', try.call(:platform_win, changed, :close, drop), ['closing', empty + [:quit]]
check 'only true gives changes up', try.call(:platform_win, changed, :new_file, 'discard_changes' => 'no'), ['unsaved_changes', []]
check 'the open file again', try.call(:platform_win, [__FILE__, 3, true], :open_file, file.merge(drop)), ['already_open', []]
check 'a Mac opens a second window', try.call(:platform_osx, changed, :open_file, file), ['opened', [[:open, 'test_units.rb']]]
check 'a Mac closes all windows', try.call(:platform_osx, changed, :close), ['unsaved_changes', []]
Sketchup.active_model = before

undo = SUMCPBridge::Undo
steps = lambda do |&block|
  $calls = []
  begin
    undo.step('outer', &block)
  rescue RuntimeError
    nil
  end
  $calls
end
check 'one undo step', steps.call { undo.start('a'); undo.commit; undo.start('b'); undo.commit; {} }, %i[start commit]
check 'an error undoes all', steps.call { undo.start('a'); undo.commit; { 'error' => 'no' } }, %i[start abort]
check 'an exception undoes all', steps.call { undo.start('a'); raise 'x' }, %i[start abort]
check 'the next command is clean', steps.call { {} }, %i[start commit]

# --- A program that speaks another protocol cannot change the model ------------------
load File.join(ops, '..', 'protocol.rb')
ours = SUMCPBridge::PROTOCOL_VERSION
problem = ->(method, theirs) { SUMCPBridge::Protocol.problem(method, theirs) }
check 'the same protocol', problem.call('ops.wall.create', ours), nil
check 'ping and hello always work', [problem.call('ping', nil), problem.call('hello', 1)], [nil, nil]
[nil, '1.0', 1].each do |theirs|
  check "an old package (#{theirs.inspect})", problem.call('ops.wall.create', theirs)&.include?('Update the Python package'), true
end
check 'a newer package', problem.call('view.set_camera', ours + 1)&.include?('Update the plugin'), true

# The plugin asks before it runs a command: the real dispatcher with one stand-in command
source = File.read(File.join(ops, '..', 'main.rb'), encoding: 'UTF-8')
dispatcher = source[/^    def process_message.*?^    end\r?$/m]
SUMCPBridge::Logger = Class.new { def self.error(_text); end } unless defined?(SUMCPBridge::Logger)
load File.join(ops, '..', 'envelope.rb')
require 'json'
SUMCPBridge.module_eval("class Dispatcher; def one_undo_step?(_m) = false\n#{dispatcher}\nend")
ran = []
server = SUMCPBridge::Dispatcher.new
server.instance_variable_set(:@handlers, { 'ops.wall.create' => ->(p) { ran << p; { 'ok' => true } } })
wire = Class.new { attr_reader :sent; def send_message(text) = @sent = JSON.parse(text) }.new
send = lambda do |fields|
  server.process_message(JSON.generate({ 'id' => 7, 'method' => 'ops.wall.create' }.merge(fields)), wire)
  wire.sent
end
check 'an old package is refused', send.call({}).dig('error', 'code'), -32005
check 'and nothing ran', ran, []
check 'the right package is served', send.call('protocol_version' => ours)['result'], { 'ok' => true }
check 'and it ran once', ran.size, 1

# --- Depth is along Y and height is up, although SketchUp names them the other way ---
load File.join(ops, 'query.rb')
Box = Struct.new(:min, :max) do
  def width = max.to_a[0] - min.to_a[0]
  def height = max.to_a[1] - min.to_a[1]
  def depth = max.to_a[2] - min.to_a[2]
end
Named = Struct.new(:name) { def display_name = name }
Wall = Struct.new(:bounds) do
  def get_attribute(_dictionary, key) = { 'ai_id' => 'W1', 'type' => 'wall' }[key]
  def valid? = true
  def layer = Named.new('Walls')
end
House = Struct.new(:active_view, :bounds, :active_entities) do
  def title = 'House'
  def modified? = false
  def entities = active_entities
  def layers = [Named.new('Walls')]
  def materials = []
end
# A wall 4000 long, 200 thick and 2700 high
box = Box.new(Geom::Point3d.new(0, 0, 0), Geom::Point3d.new(4000, 200, 2700))
house = House.new(model.active_view, box, [Wall.new(box)])
Sketchup.define_singleton_method(:active_model) { house }
size = ->(bounds, suffix = '') { %w[width depth height].map { |k| bounds[k + suffix] } }
SUMCPBridge::Spec.define_singleton_method(:read) { |*_| nil }
check 'scene_summary', size.call(SUMCPBridge::Ops::Query.scene_summary({})['bounds'], '_in'), [4000, 200, 2700]
check 'export_json', size.call(SUMCPBridge::Ops::Query.export_json({})['entities'][0]['bounds']), [4000, 200, 2700]
seen = SUMCPBridge::Ops::Capture._build_scene_at_view(house, box, 'iso', 800, 600)
check 'capture', size.call(seen['visible_entities'][0]['bounds']), [4000, 200, 2700]

puts $failed.zero? ? 'All plugin checks passed.' : "#{$failed} failed"
exit($failed.zero? ? 0 : 1)
