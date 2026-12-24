# tests/ruby/test_units.rb — camera and dimensions take and return millimetres.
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
  same = got.flatten.zip(expected.flatten).all? { |a, b| (a - b).abs < 1e-6 }
  return if same && got.flatten.size == expected.flatten.size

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

reply = view.orbit({})
check 'orbit reply', [reply['eye'], reply['target']], [[2794, -254, 0], [254, 0, 482.6]]

dimension = SUMCPBridge::Ops::Dimension
dimension.create('ai_id' => 'D', 'start_pt' => [0, 0, 0], 'end_pt' => [6096, 0, 0], 'offset_vector' => [0, -508, 0])
made = model.active_entities.added
check 'dimension', [made.start.to_a, made.end.to_a, made.offset.to_a], [[0, 0, 0], [240, 0, 0], [0, -20, 0]]
dimension.create('start_pt' => [0, 0, 0], 'end_pt' => [2540, 0, 0])
check 'dimension without offset', model.active_entities.added.offset.to_a, [0, 0, 250 / 25.4]

puts $failed.zero? ? 'All units are millimetres.' : "#{$failed} failed"
exit($failed.zero? ? 0 : 1)
