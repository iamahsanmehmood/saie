require 'json'
require_relative '../ai_id'
require_relative '../logger'
require_relative '../undo'

module SUMCPBridge
  module Ops
    # Puts a finished .skp file into the open model as one component, and later puts a newer
    # version in its place.
    #
    # SketchUp gives a component definition a new guid after any change inside it, however
    # deep, but not when the whole is moved, tagged or gets an attribute. The guid written
    # down here therefore tells whether somebody has worked on the component since.
    module LiveBuild
      DICT = 'su_mcp_bridge'.freeze
      MM = 1.0 / 25.4
      Z = Geom::Vector3d.new(0, 0, 1).freeze unless const_defined?(:Z)

      # Params:
      #   name              (str)     : ai_id and name of the component
      #   path              (str)     : the .skp file to load
      #   position_mm       ([x,y,z]) : optional; an earlier version keeps its place without it
      #   rotation_deg      (float)   : optional, around Z
      #   replace_changed   (bool)    : also replace a version that was changed by hand
      def self.put(params)
        model = Sketchup.active_model
        name = params['name'].to_s.strip
        path = params['path'].to_s
        return { 'error' => 'name is required' } if name.empty?
        return { 'error' => "File not found: #{path}" } unless File.file?(path)
        if model.active_path
          return { 'error' => 'A group or component is open for editing in SketchUp. Ask the user to close it, then try again. Nothing was changed.' }
        end

        old = _versions(model, name)
        problem = _problem(old, name, params['replace_changed'] == true)
        return problem if problem

        SUMCPBridge::Undo.start("Build #{name}")
        places = old.map { |instance| _place_of(instance) }
        _remove(model, old)
        before = model.materials.map(&:name)
        definition = model.definitions.load(path)
        raise "SketchUp could not load #{path}" unless definition
        definition.name = name
        added = model.materials.map(&:name) - before
        places = [{ parent: model.entities, move: nil }] if places.empty?
        places.each do |place|
          move = place[:move]
          move = _move(params, move) if move.nil? || params['position_mm'] || params['rotation_deg']
          instance = place[:parent].add_instance(definition, move)
          instance.name = name
          _give(instance, place)
          SUMCPBridge::AI_ID.set(instance, name)
          instance.set_attribute(DICT, 'type', 'live_build')
          instance.set_attribute(DICT, 'built_guid', definition.guid)
          instance.set_attribute(DICT, 'built_materials', JSON.generate(added))
        end
        SUMCPBridge::Undo.commit

        reply = { 'status' => old.empty? ? 'placed' : 'replaced', 'name' => name, 'copies' => places.size,
                  'definition' => definition.name }
        renamed = added.map { |n| [n[/\A(.+?)\d+\z/, 1], n] }.select { |was, _| was && before.include?(was) }
        reply['renamed_materials'] = renamed.to_h unless renamed.empty?
        reply
      rescue => e
        SUMCPBridge::Undo.abort rescue nil
        SUMCPBridge::Logger.error("ops.live_build.put failed: #{e.message}")
        { 'error' => "The build was not put into the model, which is unchanged: #{e.message}" }
      end

      # Every copy of an earlier version, also those inside other groups.
      def self._versions(model, name)
        model.definitions.flat_map { |d| d.instances.to_a }.select do |i|
          i.valid? && i.get_attribute(DICT, SUMCPBridge::AI_ID::KEY_NAME) == name
        end
      end

      def self._problem(old, name, replace_changed)
        if old.any? { |i| i.get_attribute(DICT, 'type') != 'live_build' }
          return { 'error' => "The model already has something else named '#{name}'. Choose another name. Nothing was changed." }
        end
        if old.any?(&:locked?)
          return { 'error' => "'#{name}' is locked in SketchUp. Ask the user to unlock it. Nothing was changed." }
        end
        changed = old.count { |i| i.definition.guid != i.get_attribute(DICT, 'built_guid') }
        return if changed.zero? || replace_changed
        { 'error' => "'#{name}' was changed by hand in SketchUp since it was built, and the new version would lose that. " \
                     'Nothing was changed. Ask the user: replace it all the same (replace_changed=true), or build under another name?',
          'changed_by_hand' => changed }
      end

      def self._place_of(instance)
        { parent: instance.parent.is_a?(Sketchup::Model) ? instance.parent.entities : instance.parent.entities,
          move: instance.transformation, layer: instance.layer, material: instance.material,
          hidden: instance.hidden?, name: instance.name }
      end

      def self._give(instance, place)
        return unless place.key?(:layer)
        instance.layer = place[:layer]
        instance.material = place[:material] if place[:material]&.valid?
        instance.hidden = place[:hidden]
        instance.name = place[:name]
      end

      def self._move(params, now)
        x, y, z = (params['position_mm'] || (now ? now.origin.to_a.map { |v| v / MM } : [0, 0, 0])).map { |v| v.to_f * MM }
        turn = Geom::Transformation.rotation(Geom::Point3d.new(0, 0, 0), Z, params['rotation_deg'].to_f.degrees)
        Geom::Transformation.translation(Geom::Vector3d.new(x, y, z)) * turn
      end

      # Takes the old version away with the parts and materials that came with it, so that the
      # new ones keep their names. What is also used elsewhere in the model stays.
      def self._remove(model, old)
        return if old.empty?
        own = old.flat_map { |i| JSON.parse(i.get_attribute(DICT, 'built_materials') || '[]') }.uniq
        parts = []
        collect = lambda do |definition|
          next if parts.include?(definition)
          parts << definition
          definition.entities.each { |e| collect.call(e.definition) if e.respond_to?(:definition) }
        end
        old.map(&:definition).uniq.each { |d| collect.call(d) }
        old.each(&:erase!)
        # From the whole down to its parts: a part is free once everything around it is gone
        loop do
          free, parts = parts.partition { |d| d.valid? && d.instances.empty? }
          break if free.empty?
          free.each { |d| model.definitions.remove(d) }
        end
        own -= _used_materials(model)
        own.each { |n| model.materials.remove(model.materials[n]) if model.materials[n] }
      end

      def self._used_materials(model)
        used = {}
        look = lambda do |entities|
          entities.each do |e|
            used[e.material] = true if e.respond_to?(:material) && e.material
            used[e.back_material] = true if e.respond_to?(:back_material) && e.back_material
          end
        end
        look.call(model.entities)
        model.definitions.each { |d| look.call(d.entities) }
        used.keys.map(&:name)
      end
    end
  end
end
